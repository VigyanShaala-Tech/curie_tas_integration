"""Verify the Career Exploration packet and its held review."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.curie.api import AdminCurieReviewAPIView, StudentCurieReviewAPIView
from tas_app.curie.constants import ASSIGNMENT_TYPE_EXPLORATION
from tas_app.curie.submit import submit_student_submission
from tas_app.models import CurieReview, Submission
from tas_app.tests.test_curie_slice import SLICE_SETTINGS, _scores
from tas_app.tests.test_models import (
    SubmissionFactory,
    TemplateBlockFactory,
    TemplateFactory,
    TemplateTypeFactory,
    UserFactory,
)
from tas_app.views import CurieReviewCallbackAPIView


WORKSHEET_FIELDS = (
    "ce-name", "ce-progression-student", "ce-subject", "ce-common-answer", "ce-notes-answer",
    *(f"ce-career{career}-{field}" for career in (1, 2) for field in ("name", "impact")),
    *(f"ce-c{career}-r{job}-{field}" for career in (1, 2) for job in (1, 2, 3)
      for field in ("title", "company", "responsibility", "salary")),
    *(f"ce-stage{stage}-{field}" for stage in (1, 2, 3)
      for field in ("title", "responsibility", "contribution", "salary")),
)
EXPECTED_WEIGHTS = {
    "ce-subject": 8,
    "ce-career1-name": 8,
    "ce-career1-job-examples": 12,
    "ce-career2-name": 8,
    "ce-career2-job-examples": 12,
    "ce-common-answer": 12,
    "ce-stage1-title": 10,
    "ce-stage2-title": 10,
    "ce-stage3-title": 10,
    "ce-progression-coherence": 10,
}


@override_settings(**{**SLICE_SETTINGS, "CURIE_AUTO_PUBLISH": False})
class CareerExplorationReviewTest(TestCase):
    @patch("tas_app.curie.celery_tasks.deliver_curie_trigger.delay")
    @patch("tas_app.curie.submit.generate_submission_pdf")
    def test_submission_and_held_callback(self, _generate_pdf, enqueue):
        answers = {field: f"Answer for {field}" for field in WORKSHEET_FIELDS}
        answers["ce-c1-r2-salary"] = ""
        template = TemplateFactory(
            template_type=TemplateTypeFactory(slug=ASSIGNMENT_TYPE_EXPLORATION),
            fields=[{"id": field, "label": field} for field in answers],
        )
        submission = SubmissionFactory(
            template_block=TemplateBlockFactory(template=template, curie_enabled=True),
            status=Submission.STATUS_DRAFT,
        )
        with self.captureOnCommitCallbacks(execute=True):
            submit_student_submission(pk=submission.pk, student=submission.student, form_data=answers)
        review = CurieReview.objects.get(submission=submission)
        enqueue.assert_called_once_with(str(review.trigger_id))
        packet = review.trigger_payload["form_data"]
        self.assertEqual(review.trigger_payload["assignment_type"], ASSIGNMENT_TYPE_EXPLORATION)
        self.assertEqual(set(packet), set(EXPECTED_WEIGHTS))
        self.assertNotIn(answers["ce-name"], str(packet))
        self.assertNotIn(answers["ce-progression-student"], str(packet))
        jobs = packet["ce-career1-job-examples"]["answer"]
        self.assertLess(jobs.index("Job 1:"), jobs.index("Job 2:"))
        self.assertIn("ce-c1-r2-salary: \n", jobs)
        self.assertIn(answers["ce-career2-impact"], packet["ce-common-answer"]["answer"])
        progression = packet["ce-progression-coherence"]["answer"]
        self.assertIn(answers["ce-notes-answer"], progression)
        self.assertIn(answers["ce-stage3-contribution"], progression)
        self.assertEqual(submission.tas_submission_versions.get().form_data, answers)

        payload = {
            **{key: review.trigger_payload[key] for key in (
                "trigger_id", "user_id", "submission_id", "submission_version_number",
            )},
            "result": "success",
            "overall_feedback": "This identifies two distinct career pathways.",
            "gate_criterion_scores": _scores((6, 6, 6)),
            "field_feedback": [
                {"field_id": field, "weight": weight, "comment": "Evidence supplied.",
                 "criterion_scores": _scores((6, 6, 6))}
                for field, weight in reversed(EXPECTED_WEIGHTS.items())
            ],
        }
        factory = APIRequestFactory()

        def callback():
            request = factory.post("/callback/", payload, format="json", HTTP_X_CURIE_SHARED_SECRET="test-shared-secret")
            return CurieReviewCallbackAPIView.as_view()(request, trigger_id=review.trigger_id)

        payload["field_feedback"][0]["weight"] += 1
        self.assertEqual(callback().status_code, 400)
        payload["field_feedback"][0]["weight"] -= 1
        self.assertEqual(callback().status_code, 200)
        review.refresh_from_db()
        self.assertTrue(review.publication_held)
        self.assertEqual(review.verdict, CurieReview.VERDICT_ACCEPTED)

        def learner_review():
            request = factory.get("/curie-review/")
            force_authenticate(request, user=submission.student)
            return StudentCurieReviewAPIView.as_view()(request, pk=submission.pk).data

        self.assertEqual(learner_review()["field_feedback"], [])
        request = factory.post("/curie-review/")
        force_authenticate(request, user=UserFactory(is_staff=True))
        self.assertEqual(AdminCurieReviewAPIView.as_view()(request, pk=submission.pk).status_code, 200)
        self.assertEqual([row["field_id"] for row in learner_review()["field_feedback"]], list(EXPECTED_WEIGHTS))
