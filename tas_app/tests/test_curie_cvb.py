"""Career Vision Board uses its own worksheet and callback contract."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.curie.api import AdminCurieReviewAPIView, StudentCurieReviewAPIView
from tas_app.curie.constants import ASSIGNMENT_TYPE_CVB, CVB_COMPONENT_IDS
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


CVB_WORKSHEET_IDS = (
    "cv-name", "cv-goal-a-name", "cv-goal-a-excite", "cv-goal-a-benefit",
    "cv-a-1-action", "cv-a-1-proof", "cv-a-3-action", "cv-a-3-proof", "cv-a-5-action", "cv-a-5-proof",
    "cv-goal-b-name", "cv-goal-b-why", "cv-goal-b-when",
    "cv-b-1-action", "cv-b-1-proof", "cv-b-3-action", "cv-b-3-proof", "cv-b-5-action", "cv-b-5-proof",
    "cv-change", "cv-strengths", "cv-constant", "cv-first-step-answer",
)


@override_settings(**{**SLICE_SETTINGS, "CURIE_AUTO_PUBLISH": False})
class CareerVisionBoardReviewTest(TestCase):
    @patch("tas_app.curie.celery_tasks.deliver_curie_trigger.delay")
    @patch("tas_app.curie.submit.generate_submission_pdf")
    def test_submit_hold_and_publish_gate_free_review(self, _generate_pdf, deliver_trigger):
        template_type = TemplateTypeFactory(slug=ASSIGNMENT_TYPE_CVB)
        template = TemplateFactory(
            template_type=template_type,
            fields=[{"id": field_id, "label": field_id} for field_id in CVB_WORKSHEET_IDS],
        )
        block = TemplateBlockFactory(template=template, curie_enabled=True)
        submission = SubmissionFactory(template_block=block, status=Submission.STATUS_DRAFT)
        answers = {field_id: f"Answer for {field_id}" for field_id in CVB_WORKSHEET_IDS}

        with self.captureOnCommitCallbacks(execute=True):
            submit_student_submission(pk=submission.pk, student=submission.student, form_data=answers)

        review = CurieReview.objects.get(submission=submission)
        deliver_trigger.assert_called_once_with(str(review.trigger_id))
        self.assertEqual(review.trigger_payload["assignment_type"], ASSIGNMENT_TYPE_CVB)
        packet = review.trigger_payload["form_data"]
        self.assertEqual(len(packet), 17)
        self.assertEqual(set(packet), set(CVB_COMPONENT_IDS))
        self.assertIn(answers["cv-goal-a-excite"], packet["cv-goal-a-name"]["answer"])
        self.assertIn(answers["cv-b-3-proof"], packet["cv-b-progress-indicators"]["answer"])
        self.assertIn(answers["cv-a-5-action"], packet["cv-a-milestone-progression"]["answer"])
        self.assertEqual(submission.tas_submission_versions.get().form_data, answers)

        payload = {
            **{key: review.trigger_payload[key] for key in (
                "trigger_id", "user_id", "submission_id", "submission_version_number",
            )},
            "result": "success",
            "overall_feedback": "Good progress against the roadmap.",
            "field_feedback": [
                {"field_id": field_id, "weight": 1, "comment": "Evidence supplied.",
                 "criterion_scores": _scores((6, 6, 6))}
                for field_id in reversed(CVB_COMPONENT_IDS)
            ],
        }
        factory = APIRequestFactory()

        def callback():
            request = factory.post(
                "/callback/", payload, format="json", HTTP_X_CURIE_SHARED_SECRET="test-shared-secret",
            )
            return CurieReviewCallbackAPIView.as_view()(request, trigger_id=review.trigger_id)

        payload["field_feedback"][0]["weight"] = 0
        self.assertEqual(callback().status_code, 400)
        payload["field_feedback"][0]["weight"] = 1
        self.assertEqual(callback().status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.verdict, CurieReview.VERDICT_ACCEPTED)
        self.assertTrue(review.publication_held)
        self.assertEqual(review.gate_criterion_scores, [])

        def learner_review():
            request = factory.get("/curie-review/")
            force_authenticate(request, user=submission.student)
            response = StudentCurieReviewAPIView.as_view()(request, pk=submission.pk)
            self.assertEqual(response.status_code, 200)
            return response.data

        self.assertEqual(learner_review()["field_feedback"], [])
        request = factory.post("/curie-review/")
        force_authenticate(request, user=UserFactory(is_staff=True))
        self.assertEqual(AdminCurieReviewAPIView.as_view()(request, pk=submission.pk).status_code, 200)
        self.assertEqual(
            [row["field_id"] for row in learner_review()["field_feedback"]],
            list(CVB_COMPONENT_IDS),
        )
