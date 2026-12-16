"""Resume Builder service endpoints for externally submitted course resumes."""
from __future__ import annotations

import base64
import binascii
import hmac
import uuid
from typing import ClassVar

from common.djangoapps.student.models import CourseEnrollment
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from tas_app.curie.constants import ASSIGNMENT_TYPE_RESUME
from tas_app.curie.reads import (
    learner_review_payload,
    learner_structured_feedback_payload,
    resolve_review_for_read,
)
from tas_app.curie.resume_fields import resume_field_errors
from tas_app.curie.resume_storage import resume_pdf_storage
from tas_app.curie.settings import auto_publish, curie_enabled
from tas_app.curie.submit import CurieSubmitError, finalize_curie_submission
from tas_app.models import (
    CurieReview,
    InstructorFeedbackVersion,
    Submission,
    TemplateBlock,
)

LOOKUP_SALT = "tas.resume.lookup"
STATUS_SALT = "tas.resume.status"
MAX_PDF_BYTES = 10 * 1024 * 1024


class ResumeBuilderAPIView(APIView):
    authentication_classes: ClassVar = []
    permission_classes: ClassVar = []

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        expected = getattr(settings, "TAS_RESUME_BUILDER_SECRET", "")
        supplied = request.headers.get("X-TAS-Resume-Secret", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            raise PermissionDenied("Invalid Resume Builder credentials.")


def _block(block_id):
    configured_block = getattr(settings, "TAS_RESUME_BUILDER_BLOCK_ID", None)
    if configured_block is not None and block_id != configured_block:
        raise NotFound("Resume assessment is unavailable.")
    block = TemplateBlock.objects.filter(
        pk=block_id, template__template_type__slug=ASSIGNMENT_TYPE_RESUME, curie_enabled=True,
    ).first()
    if not block or not curie_enabled():
        raise NotFound("Resume assessment is unavailable.")
    return block


def _require_enrollment(user, block):
    if not user.is_active or not CourseEnrollment.is_enrolled(user, block.course_key):
        raise NotFound("No eligible learner was found for this assignment.")


class ResumeAccountLookupAPIView(ResumeBuilderAPIView):
    def post(self, request, block_id):
        block = _block(block_id)
        email = request.data.get("email")
        if not isinstance(email, str) or not email.strip() or len(email) > 254:
            raise ValidationError("Enter the registered email address.")
        users = list(get_user_model().objects.filter(email__iexact=email.strip(), is_active=True)[:2])
        if len(users) != 1:
            raise NotFound("No eligible learner was found for this assignment.")
        user = users[0]
        _require_enrollment(user, block)
        name = user.get_full_name().strip() or getattr(getattr(user, "profile", None), "name", "") or user.username
        token = signing.dumps({"learner": user.pk, "block": block.pk}, salt=LOOKUP_SALT)
        return Response({"name": name, "confirmation": token}, headers={"Cache-Control": "no-store"})


def _read_token(token, salt, max_age):
    if not isinstance(token, str):
        raise PermissionDenied("Missing Resume Builder access token.")
    try:
        return signing.loads(token, salt=salt, max_age=max_age)
    except signing.BadSignature as exc:
        raise PermissionDenied("Invalid or expired Resume Builder access token.") from exc


def _read_submission(data):
    try:
        request_id = uuid.UUID(str(data.get("idempotency_key")))
    except (ValueError, AttributeError) as exc:
        raise ValidationError("A UUID idempotency_key is required.") from exc
    snapshot = data.get("resume")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("personalInfo"), dict):
        raise ValidationError("Resume personalInfo and structured fields are required.")
    pdf = data.get("pdf_base64")
    if not isinstance(pdf, str) or len(pdf) > 4 * ((MAX_PDF_BYTES + 2) // 3):
        raise ValidationError("Upload a PDF no larger than 10 MB.")
    try:
        pdf_bytes = base64.b64decode(pdf, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValidationError("The submitted PDF is invalid.") from exc
    if len(pdf_bytes) > MAX_PDF_BYTES or not pdf_bytes.startswith(b"%PDF-"):
        raise ValidationError("Upload a valid PDF no larger than 10 MB.")
    return request_id, snapshot, pdf_bytes


def _receipt(review):
    token = signing.dumps({"trigger": str(review.trigger_id)}, salt=STATUS_SALT)
    return {
        "submission_id": review.submission_id,
        "version": review.submission_version_number,
        "status_token": token,
    }


def _published_feedback(review):
    return InstructorFeedbackVersion.objects.filter(
        submission_version__submission_id=review.submission_id,
        submission_version__version_number=review.submission_version_number,
        status__in=("approved", "rejected"),
    ).order_by("-version_number").first()


def _can_edit_cv(review, feedback):
    if not feedback:
        return False
    if feedback.instructor_id is not None:
        return True
    return not auto_publish() and review.status == CurieReview.STATUS_READY and not review.publication_held


def _confirmed_learner(data, block):
    claims = _read_token(data.get("confirmation"), LOOKUP_SALT, 15 * 60)
    if data.get("confirmed") is not True or claims["block"] != block.pk:
        raise PermissionDenied("Confirm the learner account for this assignment.")
    learner = get_user_model().objects.filter(pk=claims["learner"]).first()
    if learner is None:
        raise NotFound("No eligible learner was found for this assignment.")
    _require_enrollment(learner, block)
    return learner


class ResumeReviewLookupAPIView(ResumeBuilderAPIView):
    def post(self, request, block_id):
        block = _block(block_id)
        learner = _confirmed_learner(request.data, block)
        review = CurieReview.objects.filter(
            submission__student=learner,
            submission__template_block=block,
            trigger_payload__assignment_type=ASSIGNMENT_TYPE_RESUME,
        ).order_by("-submission_version_number").first()
        if review is None:
            raise NotFound("No submitted CV review was found for this assignment.")
        return Response(_receipt(review), headers={"Cache-Control": "no-store"})


class ResumeSubmissionAPIView(ResumeBuilderAPIView):
    def post(self, request, block_id):
        block = _block(block_id)
        learner = _confirmed_learner(request.data, block)
        request_id, snapshot, pdf_bytes = _read_submission(request.data)
        with transaction.atomic():
            submission, _ = Submission.objects.get_or_create(
                student=learner,
                course_key=block.course_key,
                usage_key=block.usage_key,
                defaults={"template_block": block},
            )
            submission = Submission.objects.select_for_update().get(pk=submission.pk)
            existing = CurieReview.objects.filter(trigger_id=request_id).first()
            if existing:
                if existing.submission_id != submission.pk:
                    return Response({"detail": "Submission key is already in use."}, status=409)
                version = submission.tas_submission_versions.get(version_number=existing.submission_version_number)
                with resume_pdf_storage().open(version.pdf.name, "rb") as saved_pdf:
                    same_pdf = saved_pdf.read(MAX_PDF_BYTES + 1) == pdf_bytes
                if version.form_data != snapshot or not same_pdf:
                    return Response({"detail": "Submission key belongs to different content."}, status=409)
                return Response(_receipt(existing), headers={"Cache-Control": "no-store"})
            errors = resume_field_errors(snapshot)
            if errors:
                raise ValidationError({"detail": " ".join(errors.values()), "fields": errors})
            previous_pdf = submission.pdf.name
            try:
                with transaction.atomic():
                    finalize_curie_submission(
                        submission, snapshot, request=request,
                        pdf=ContentFile(pdf_bytes), trigger_id=request_id,
                    )
            except Exception as exc:
                if submission.pdf.name and submission.pdf.name != previous_pdf:
                    resume_pdf_storage().delete(submission.pdf.name)
                if isinstance(exc, CurieSubmitError):
                    transaction.set_rollback(True)
                    return Response({"detail": exc.detail, **exc.extra}, status=exc.status_code)
                raise
            review = CurieReview.objects.get(trigger_id=request_id)
        return Response(_receipt(review), status=201, headers={"Cache-Control": "no-store"})


class ResumeStatusAPIView(ResumeBuilderAPIView):
    def post(self, request):
        claims = _read_token(request.data.get("status_token"), STATUS_SALT, 7 * 24 * 3600)
        review = CurieReview.objects.select_related("submission").filter(trigger_id=claims["trigger"]).first()
        if not review or (review.trigger_payload or {}).get("assignment_type") != ASSIGNMENT_TYPE_RESUME:
            raise NotFound("Resume review not found.")
        version = review.submission_version_number
        submission = review.submission
        current_review = resolve_review_for_read(submission, version)
        result = learner_review_payload(current_review)
        published = _published_feedback(review)
        if published:
            feedback = learner_structured_feedback_payload(published.structured_feedback)
            if feedback:
                result.update(feedback, status="ready", awaiting_instructor_approval=False)
            elif published.instructor_id is not None:
                result.update(
                    status="ready",
                    awaiting_instructor_approval=False,
                    verdict="accepted" if published.status == "approved" else "rejected",
                    overall_feedback=published.comment,
                    field_feedback=[],
                )
        result["cv_available"] = True
        result["can_edit_cv"] = _can_edit_cv(review, published)
        return Response(result, headers={"Cache-Control": "no-store"})
