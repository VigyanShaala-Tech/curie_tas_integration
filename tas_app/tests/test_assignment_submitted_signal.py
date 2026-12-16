"""
Tests that ``tas_app.signals.assignment_submitted`` fires exactly when a learner
finalizes a submission.
"""

from typing import ClassVar

import factory
from django.contrib.auth import get_user_model
from django.test import TestCase
from opaque_keys.edx.keys import CourseKey, UsageKey
from rest_framework.test import APIRequestFactory, force_authenticate

from tas_app.models import Submission, Template, TemplateBlock, TemplateType
from tas_app.signals import assignment_submitted
from tas_app.views import (
    StudentSubmissionCreateAPIView,
    StudentSubmissionDetailAPIView,
    StudentSubmissionSubmitAPIView,
)

User = get_user_model()


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User

    username = factory.Sequence(lambda n: f"sig_user_{n}")
    email = factory.Sequence(lambda n: f"sig_user_{n}@example.com")


class TemplateTypeFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = TemplateType

    name = factory.Sequence(lambda n: f"Sig Type {n}")
    slug = factory.Sequence(lambda n: f"sig-type-{n}")
    description = "desc"


class TemplateFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Template

    template_type = factory.SubFactory(TemplateTypeFactory)
    name = factory.Sequence(lambda n: f"Sig Template {n}")
    image_width = 1024
    image_height = 768
    fields: ClassVar = [{"id": "answer", "label": "Answer", "active": True}]
    field_positions: ClassVar = {"answer": {"x": 10, "y": 10}}
    created_by = factory.SubFactory(UserFactory)


class TemplateBlockFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = TemplateBlock

    template = factory.SubFactory(TemplateFactory)
    usage_key = factory.Sequence(lambda n: UsageKey.from_string(f"block-v1:edX+DemoX+2026_T1+type@tas+block@sig{n}"))
    course_key = factory.LazyFunction(lambda: CourseKey.from_string("course-v1:edX+DemoX+2026_T1"))
    assigned_by = factory.SubFactory(UserFactory)
    display_name = "Lab Report 1"


class SubmissionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Submission

    student = factory.SubFactory(UserFactory)
    template_block = factory.SubFactory(TemplateBlockFactory)
    course_key = factory.LazyAttribute(lambda o: o.template_block.course_key)
    usage_key = factory.LazyAttribute(lambda o: o.template_block.usage_key)
    form_data: ClassVar = {"answer": "draft text"}
    status = Submission.STATUS_DRAFT
    version_number = 1


class AssignmentSubmittedSignalTest(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.fired = []
        assignment_submitted.connect(self._receiver, dispatch_uid="test-assignment-submitted")
        self.addCleanup(assignment_submitted.disconnect, dispatch_uid="test-assignment-submitted")

    def _receiver(self, sender, submission, user, **kwargs):
        self.fired.append((sender, submission, user))

    def _submit(self, submission):
        request = self.factory.post(f"/api/v1/student-submission/{submission.pk}/submit/")
        force_authenticate(request, user=submission.student)
        # TestCase wraps each test in a transaction that never commits, so
        # transaction.on_commit hooks must be captured and executed explicitly.
        with self.captureOnCommitCallbacks(execute=True):
            return StudentSubmissionSubmitAPIView.as_view()(request, pk=submission.pk)

    def _create(self, user, block, status_value):
        request = self.factory.post(
            "/api/v1/student-submission/",
            {
                "template_block_id": str(block.pk),
                "course_key": str(block.course_key),
                "usage_key": str(block.usage_key),
                "form_data": {"answer": "final"},
                "status": status_value,
            },
            format="json",
        )
        force_authenticate(request, user=user)
        with self.captureOnCommitCallbacks(execute=True):
            return StudentSubmissionCreateAPIView.as_view()(request)

    def test_submit_endpoint_fires_signal_with_submission_and_user(self):
        submission = SubmissionFactory()

        response = self._submit(submission)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.fired), 1)
        sender, fired_submission, user = self.fired[0]
        self.assertIs(sender, Submission)
        self.assertEqual(fired_submission.pk, submission.pk)
        self.assertEqual(fired_submission.status, Submission.STATUS_SUBMITTED)
        self.assertIsNotNone(fired_submission.submitted_at)
        self.assertEqual(user, submission.student)

    def test_submit_endpoint_409_on_already_submitted_does_not_fire(self):
        submission = SubmissionFactory(status=Submission.STATUS_SUBMITTED)

        response = self._submit(submission)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.fired, [])

    def test_create_with_status_submitted_fires_once(self):
        block = TemplateBlockFactory()
        user = UserFactory()

        first = self._create(user, block, Submission.STATUS_SUBMITTED)
        second = self._create(user, block, Submission.STATUS_SUBMITTED)  # already finalized -> unchanged

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(self.fired), 1)
        self.assertEqual(self.fired[0][1].student, user)

    def test_create_or_save_as_draft_does_not_fire(self):
        block = TemplateBlockFactory()
        user = UserFactory()

        response = self._create(user, block, Submission.STATUS_DRAFT)
        self.assertEqual(response.status_code, 201)

        submission = Submission.objects.get(student=user, usage_key=block.usage_key)
        request = self.factory.patch(
            f"/api/v1/student-submission/{submission.pk}/", {"form_data": {"answer": "more"}}, format="json"
        )
        force_authenticate(request, user=user)
        with self.captureOnCommitCallbacks(execute=True):
            StudentSubmissionDetailAPIView.as_view()(request, pk=submission.pk)

        self.assertEqual(self.fired, [])

    def test_failing_receiver_does_not_break_submission(self):
        def boom(sender, **kwargs):
            raise RuntimeError("receiver exploded")

        assignment_submitted.connect(boom, dispatch_uid="test-boom")
        self.addCleanup(assignment_submitted.disconnect, dispatch_uid="test-boom")
        submission = SubmissionFactory()

        with self.assertLogs("tas_app.notifications", level="ERROR") as logs:
            response = self._submit(submission)

        self.assertEqual(response.status_code, 200)
        submission.refresh_from_db()
        self.assertEqual(submission.status, Submission.STATUS_SUBMITTED)
        self.assertTrue(any("receiver exploded" in line for line in logs.output))
