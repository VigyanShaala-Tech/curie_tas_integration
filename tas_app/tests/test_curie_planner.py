"""Career Planner submits its full rubric packet and publishes after approval."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.curie.api import AdminCurieReviewAPIView, StudentCurieReviewAPIView
from tas_app.curie.constants import ASSIGNMENT_TYPE_PLANNER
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
    "name", "subject", "role", "workplace", "impact", "roles", "organisations",
    "hard-have", "hard-need", "soft-have", "soft-need", "mentors-answer", "reflection-answer",
)


@override_settings(**{**SLICE_SETTINGS, "CURIE_AUTO_PUBLISH": False})
class CareerPlannerReviewTest(TestCase):
    @patch("tas_app.curie.celery_tasks.deliver_curie_trigger.delay")
    @patch("tas_app.curie.submit.generate_submission_pdf")
    def test_packet_callback_and_publication(self, _generate_pdf, enqueue):
        answers = {f"cp-{goal}-{field}": f"{goal} {field}" for goal in ("A", "B") for field in WORKSHEET_FIELDS}
        answers["cp-B-soft-need"] = ""
        template = TemplateFactory(
            template_type=TemplateTypeFactory(slug=ASSIGNMENT_TYPE_PLANNER),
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
        self.assertEqual(review.trigger_payload["assignment_type"], ASSIGNMENT_TYPE_PLANNER)
        packet = review.trigger_payload["form_data"]
        self.assertEqual(len(packet), 14)
        self.assertNotIn("cp-A-name", packet)
        self.assertNotIn("A name", packet["cp-overall-coherence"]["answer"])
        self.assertIn("A subject", packet["cp-A-role"]["answer"])
        self.assertIn("B impact", packet["cp-cross-goal-alignment"]["answer"])
        self.assertIn("A mentors-answer", packet["cp-overall-coherence"]["answer"])
        self.assertIn("cp-B-soft-need: ", packet["cp-B-skills"]["answer"])
        self.assertEqual(submission.tas_submission_versions.get().form_data, answers)

        weights = {
            **{f"cp-{goal}-{field}": weight for goal in ("A", "B") for field, weight in (
                ("role", 15), ("reflection-answer", 15), ("roles", 15),
                ("organisations", 15), ("skills", 20), ("mentors-answer", 10),
            )},
            "cp-cross-goal-alignment": 10,
            "cp-overall-coherence": 10,
        }
        self.assertEqual(set(packet), set(weights))
        payload = {
            **{key: review.trigger_payload[key] for key in (
                "trigger_id", "user_id", "submission_id", "submission_version_number",
            )},
            "result": "success",
            "overall_feedback": "Both career goals meet the requirements.",
            "gate_criterion_scores": [],
            "field_feedback": [
                {"field_id": field, "weight": weight, "comment": "Evidence supplied.",
                 "criterion_scores": _scores((6, 6, 6))}
                for field, weight in reversed(weights.items())
            ],
        }
        factory = APIRequestFactory()

        def callback():
            request = factory.post("/callback/", payload, format="json", HTTP_X_CURIE_SHARED_SECRET="test-shared-secret")
            return CurieReviewCallbackAPIView.as_view()(request, trigger_id=review.trigger_id)

        self.assertEqual(callback().status_code, 400)
        payload["gate_criterion_scores"] = _scores((6, 6, 6))
        payload["field_feedback"][0]["weight"] += 1
        self.assertEqual(callback().status_code, 400)
        payload["field_feedback"][0]["weight"] -= 1
        self.assertEqual(callback().status_code, 200)
        review.refresh_from_db()
        self.assertEqual(review.verdict, CurieReview.VERDICT_ACCEPTED)
        self.assertTrue(review.publication_held)

        def learner_review():
            request = factory.get("/curie-review/")
            force_authenticate(request, user=submission.student)
            return StudentCurieReviewAPIView.as_view()(request, pk=submission.pk).data

        self.assertEqual(learner_review()["field_feedback"], [])
        request = factory.post("/curie-review/")
        force_authenticate(request, user=UserFactory(is_staff=True))
        self.assertEqual(AdminCurieReviewAPIView.as_view()(request, pk=submission.pk).status_code, 200)
        self.assertEqual([row["field_id"] for row in learner_review()["field_feedback"]], list(weights))
