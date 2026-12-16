"""Thin-slice trigger payload and callback view tests."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.curie.api import AdminCurieReviewAPIView
from tas_app.curie.callback import apply_callback
from tas_app.curie.trigger import (
    SWOT_COMBINED_REFLECTION_LABEL,
    build_trigger_form_data,
    build_trigger_payload,
    maybe_start_curie_review,
)
from tas_app.models import CurieReview, InstructorFeedback, Submission
from tas_app.tests.test_models import (
    SubmissionFactory,
    TemplateBlockFactory,
    TemplateFactory,
    TemplateTypeFactory,
    UserFactory,
)
from tas_app.views import CurieReviewCallbackAPIView, StudentSubmissionSubmitAPIView

SWOT_FIELDS = [
    {"id": "goal", "label": "Goal Definition - Short-Term STEM Goal", "active": True},
    {"id": "strength", "label": "Strengths (Internal)", "active": True},
    {"id": "contribution", "label": "Contribution to Something Larger (reflection)", "active": True},
]

REVISED_SWOT_FIELDS = [
    {"id": "goal", "label": "Goal Definition - Short-Term STEM Goal", "active": True},
    {"id": "strength", "label": "Strengths (Internal)", "active": True},
    {"id": "weakness", "label": "Weaknesses (Internal)", "active": True},
    {"id": "opportunity", "label": "Opportunities (External)", "active": True},
    {"id": "threat", "label": "Threats (External)", "active": True},
    {"id": "action_plans", "label": "3 Action Plans (Using SWOT Combinations)", "active": True},
    {
        "id": "contribution",
        "label": "Contribution to Something Larger (reflection)",
        "active": True,
    },
    {"id": "reflection", "label": "Personal Development Reflection", "active": True},
]

REVISED_SWOT_FORM_DATA = {
    "goal": "Complete a field research project.",
    "strength": "I analyse evidence carefully.",
    "weakness": "I hesitate when presenting.",
    "opportunity": "A local lab offers mentoring.",
    "threat": "Travel time may limit participation.",
    "action_plans": "Use mentoring, practise presentations, and plan travel.",
    "contribution": "I will share the resulting dataset with local schools.",
    "reflection": "I will develop technical, mental, and personal resilience.",
}


def _scores(values):
    names = ("Task Relevance", "Reasoning / Understanding", "Specificity & Evidence")
    return [{"criterion": name, "score": value, "max_score": 10} for name, value in zip(names, values)]


def _success_payload(review):
    if not review.trigger_payload:
        review.trigger_payload = build_trigger_payload(review, review.submission)
        review.save(update_fields=["trigger_payload", "modified"])
    return {
        "trigger_id": str(review.trigger_id),
        "user_id": str(review.submission.student_id),
        "submission_id": str(review.submission_id),
        "submission_version_number": review.submission_version_number,
        "result": "success",
        "gate_criterion_scores": _scores((9, 8, 9)),
        "field_feedback": [
            {
                "field_id": "goal",
                "weight": 1,
                "comment": "Goal is specific.",
                "criterion_scores": _scores((9, 8, 9)),
            },
            {
                "field_id": "strength",
                "weight": 1,
                "comment": "Strength is evidenced.",
                "criterion_scores": _scores((9, 8, 9)),
            },
            {
                "field_id": "contribution",
                "weight": 0,
                "comment": "Keep this reflection.",
                "criterion_scores": _scores((9, 8, 9)),
            },
        ],
        "overall_feedback": "Strong submission overall. Your answers form a coherent SWOT.",
    }


SLICE_SETTINGS = {
    "CURIE_ENABLED": True,
    "CURIE_AUTO_PUBLISH": True,
    "CURIE_TRIGGER_URL": "https://curie-stub.example/api/v1/assessment-reviews/",
    "CURIE_CALLBACK_BASE_URL": "http://lms.example",
    "CURIE_AUTH_HEADER_NAME": "X-Curie-Shared-Secret",
    "CURIE_SHARED_SECRET": "test-shared-secret",
    "CURIE_CONNECT_TIMEOUT_SECONDS": 3,
    "CURIE_REQUEST_TIMEOUT_SECONDS": 10,
    "CURIE_REVIEW_TIMEOUT_SECONDS": 300,
    "CURIE_REVIEW_MAX_WAIT_SECONDS": 1800,
    "CURIE_COMPONENT_PASS_THRESHOLD": 6.0,
}


def _swot_submission(**kwargs):
    template_type = TemplateTypeFactory(slug="swot", name="SWOT")
    template = TemplateFactory(template_type=template_type, fields=SWOT_FIELDS)
    block = TemplateBlockFactory(template=template, curie_enabled=True)
    defaults = {
        "template_block": block,
        "form_data": {
            "goal": "Complete the NPTEL Python course by March 2027.",
            "strength": "I led my robotics team through a wiring failure.",
            "contribution": "I will share course notes with my peers.",
        },
        "status": Submission.STATUS_DRAFT,
        "version_number": 1,
    }
    defaults.update(kwargs)
    return SubmissionFactory(**defaults)


def _revised_swot_submission(**kwargs):
    submission = _swot_submission(**kwargs)
    template = submission.template_block.template
    template.fields = REVISED_SWOT_FIELDS
    template.save(update_fields=["fields", "modified"])
    submission.form_data = REVISED_SWOT_FORM_DATA
    submission.save(update_fields=["form_data", "modified"])
    return submission


def _revised_success_payload(review):
    if not review.trigger_payload:
        review.trigger_payload = build_trigger_payload(review, review.submission)
        review.save(update_fields=["trigger_payload", "modified"])
    field_ids = list(review.trigger_payload["form_data"])
    return {
        "trigger_id": str(review.trigger_id),
        "user_id": str(review.submission.student_id),
        "submission_id": str(review.submission_id),
        "submission_version_number": review.submission_version_number,
        "result": "success",
        "gate_criterion_scores": _scores((9, 8, 9)),
        "field_feedback": [
            {
                "field_id": field_id,
                "weight": 2 if field_id == "action_plans" else 1,
                "comment": f"Feedback for {field_id}.",
                "criterion_scores": _scores((9, 8, 9)),
            }
            for field_id in field_ids
        ],
        "overall_feedback": "Strong submission overall.",
    }


@override_settings(**SLICE_SETTINGS)
class CurieTriggerPayloadTest(TestCase):
    def test_form_data_uses_label_and_answer_objects(self):
        submission = _swot_submission()
        payload = build_trigger_form_data(submission)
        self.assertEqual(
            payload["goal"],
            {
                "label": "Goal Definition - Short-Term STEM Goal",
                "answer": "Complete the NPTEL Python course by March 2027.",
            },
        )
        self.assertEqual(payload["contribution"]["answer"], "I will share course notes with my peers.")

    def test_swot_combines_final_two_answers_into_one_reflection_component(self):
        submission = _revised_swot_submission()

        payload = build_trigger_form_data(submission)

        self.assertEqual(
            list(payload),
            ["goal", "strength", "weakness", "opportunity", "threat", "action_plans", "reflection"],
        )
        self.assertNotIn("contribution", payload)
        self.assertEqual(payload["reflection"]["label"], SWOT_COMBINED_REFLECTION_LABEL)
        self.assertEqual(
            payload["reflection"]["answer"],
            "Contribution to Something Larger:\n"
            "I will share the resulting dataset with local schools.\n\n"
            "Personal Development Reflection:\n"
            "I will develop technical, mental, and personal resilience.",
        )
        submission.refresh_from_db()
        self.assertEqual(len(submission.form_data), 8)
        self.assertEqual(
            submission.form_data["contribution"],
            "I will share the resulting dataset with local schools.",
        )
        self.assertEqual(
            submission.form_data["reflection"],
            "I will develop technical, mental, and personal resilience.",
        )

    def test_trigger_payload_has_contract_fields_only(self):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        payload = build_trigger_payload(review, submission)
        self.assertEqual(
            set(payload),
            {
                "trigger_id",
                "user_id",
                "origin",
                "user_query",
                "assignment_type",
                "assignment_id",
                "submission_id",
                "submission_version_number",
                "course_id",
                "usage_key",
                "form_data",
                "callback_url",
            },
        )
        self.assertIsNone(payload["user_query"])
        self.assertEqual(payload["origin"], "tas")
        self.assertEqual(payload["assignment_type"], "swot")
        self.assertEqual(payload["submission_version_number"], 2)
        self.assertEqual(
            payload["callback_url"],
            f"http://lms.example/tas/api/v1/curie/reviews/{review.trigger_id}/callback/",
        )

    @patch("tas_app.curie.celery_tasks.deliver_curie_trigger.delay")
    def test_eligible_submit_creates_pending_review_and_enqueues_trigger(self, mocked_delay):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        with self.captureOnCommitCallbacks(execute=True):
            review = maybe_start_curie_review(submission)
        self.assertIsNotNone(review)
        self.assertEqual(review.status, CurieReview.STATUS_PENDING_EVALUATION)
        mocked_delay.assert_called_once()
        self.assertEqual(mocked_delay.call_args.args[0], str(review.trigger_id))

    def test_disabled_block_does_not_create_review(self):
        submission = _swot_submission()
        submission.template_block.curie_enabled = False
        submission.template_block.save()
        self.assertIsNone(maybe_start_curie_review(submission))
        self.assertEqual(CurieReview.objects.count(), 0)


@override_settings(**SLICE_SETTINGS)
class CurieCallbackViewTest(TestCase):
    def _post(self, trigger_id, body, secret="test-shared-secret"):
        factory = APIRequestFactory()
        headers = {}
        if secret is not None:
            headers["HTTP_X_CURIE_SHARED_SECRET"] = secret
        request = factory.post(
            f"/tas/api/v1/curie/reviews/{trigger_id}/callback/",
            body,
            format="json",
            **headers,
        )
        return CurieReviewCallbackAPIView.as_view()(request, trigger_id=trigger_id)

    def test_rejects_missing_secret(self):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        response = self._post(review.trigger_id, _success_payload(review), secret=None)
        self.assertEqual(response.status_code, 401)

    def test_success_callback_projects_instructor_feedback(self):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        response = self._post(review.trigger_id, _success_payload(review))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "applied")
        review.refresh_from_db()
        submission.refresh_from_db()
        self.assertEqual(review.status, CurieReview.STATUS_READY)
        self.assertEqual(review.verdict, CurieReview.VERDICT_ACCEPTED)
        feedback = submission.feedback
        self.assertEqual(feedback.source, InstructorFeedback.SOURCE_CURIE)
        self.assertEqual(feedback.status, "approved")
        self.assertEqual(submission.status, Submission.STATUS_APPROVED)
        self.assertIn("Strong submission overall", feedback.comment)

    def test_revised_swot_callback_accepts_one_combined_reflection_row(self):
        submission = _revised_swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        payload = _revised_success_payload(review)

        response = self._post(review.trigger_id, payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "applied")
        review.refresh_from_db()
        self.assertEqual(review.status, CurieReview.STATUS_READY)
        self.assertEqual(len(review.field_feedback), 7)
        self.assertEqual(
            [item["field_id"] for item in review.field_feedback],
            ["goal", "strength", "weakness", "opportunity", "threat", "action_plans", "reflection"],
        )
        self.assertNotIn("contribution", [item["field_id"] for item in review.field_feedback])

    def test_gate_failure_projects_feedback_as_rejected(self):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        payload = _success_payload(review)
        payload["gate_criterion_scores"] = _scores((5, 5, 4))

        response = self._post(review.trigger_id, payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "applied")
        review.refresh_from_db()
        submission.refresh_from_db()
        self.assertEqual(review.status, CurieReview.STATUS_READY)
        self.assertEqual(review.verdict, CurieReview.VERDICT_REJECTED)
        self.assertEqual(len(review.field_feedback), len(SWOT_FIELDS))
        self.assertEqual(submission.status, Submission.STATUS_REJECTED)
        self.assertEqual(submission.feedback.source, InstructorFeedback.SOURCE_CURIE)
        self.assertEqual(submission.feedback.status, "rejected")

    @patch("tas_app.notifications.assignment_reviewed.send_robust", return_value=[])
    def test_auto_publication_fires_one_review_notification_on_commit(self, notify):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self._post(review.trigger_id, _success_payload(review)).data["status"], "applied")
            notify.assert_not_called()
        notify.assert_called_once()
        self.assertIsNone(notify.call_args.kwargs["reviewer"])

        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self._post(review.trigger_id, _success_payload(review)).data["status"], "replayed")
        notify.assert_called_once()

    @override_settings(CURIE_AUTO_PUBLISH=False)
    @patch("tas_app.notifications.assignment_reviewed.send_robust", return_value=[])
    def test_only_first_explicit_publication_notifies_with_the_reviewer(self, notify):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self._post(review.trigger_id, _success_payload(review)).data["status"], "held")
        notify.assert_not_called()

        instructor = UserFactory(is_staff=True)
        for _ in range(2):
            request = APIRequestFactory().post("/publish/")
            force_authenticate(request, user=instructor)
            with self.captureOnCommitCallbacks(execute=True):
                response = AdminCurieReviewAPIView.as_view()(request, pk=submission.pk)
            self.assertEqual(response.data["status"], "published")
        notify.assert_called_once()
        self.assertEqual(notify.call_args.kwargs["reviewer"], instructor)

    def test_duplicate_success_callback_is_replayed(self):
        submission = _swot_submission(status=Submission.STATUS_SUBMITTED, version_number=2)
        review = CurieReview.objects.create(submission=submission, submission_version_number=2)
        payload = _success_payload(review)
        self.assertEqual(apply_callback(review, payload), "applied")
        review.refresh_from_db()
        self.assertEqual(apply_callback(review, payload), "replayed")


@override_settings(**SLICE_SETTINGS)
class CurieSubmitHookTest(TestCase):
    @patch("tas_app.curie.celery_tasks.deliver_curie_trigger.delay")
    @patch("tas_app.notifications.assignment_submitted.send_robust", return_value=[])
    def test_submit_endpoint_starts_curie_review(self, notify, mocked_delay):
        submission = _swot_submission(status=Submission.STATUS_DRAFT, version_number=1)
        factory = APIRequestFactory()
        request = factory.post(
            f"/tas/api/v1/student-submission/{submission.pk}/submit/",
            {"form_data": submission.form_data},
            format="json",
        )
        force_authenticate(request, user=submission.student)
        with (
            patch("tas_app.curie.submit.generate_submission_pdf"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            response = StudentSubmissionSubmitAPIView.as_view()(request, pk=submission.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(CurieReview.objects.filter(submission=submission).count(), 1)
        mocked_delay.assert_called_once()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.kwargs["user"], submission.student)

    def test_misconfigured_curie_keeps_the_draft_and_returns_503(self):
        submission = _swot_submission(status=Submission.STATUS_DRAFT, version_number=1)
        for overrides in ({"CURIE_TRIGGER_URL": ""}, {"CURIE_CONNECT_TIMEOUT_SECONDS": "invalid"}):
            with self.subTest(settings=overrides), override_settings(**overrides):
                request = APIRequestFactory().post("/submit/", {"form_data": submission.form_data}, format="json")
                force_authenticate(request, user=submission.student)
                response = StudentSubmissionSubmitAPIView.as_view()(request, pk=submission.pk)

                self.assertEqual(response.status_code, 503)
                submission.refresh_from_db()
                self.assertEqual(submission.status, Submission.STATUS_DRAFT)
                self.assertEqual(submission.version_number, 1)
                self.assertFalse(submission.curie_reviews.exists())
