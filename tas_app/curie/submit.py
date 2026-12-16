"""Atomic final-submit orchestration for CURIE-eligible assignments."""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.utils import timezone

from tas_app.curie.constants import ASSIGNMENT_TYPE_RESUME, MAX_SUBMISSION_ATTEMPTS
from tas_app.curie.settings import (
    CurieSettingsError,
    curie_enabled,
    validate_curie_settings,
)
from tas_app.curie.transitions import (
    attempt_count,
    is_at_attempt_cap,
    is_curie_eligible,
    legal_curie_resubmit,
)
from tas_app.curie.trigger import enqueue_trigger
from tas_app.models import (
    CurieReview,
    InstructorFeedback,
    InstructorFeedbackVersion,
    Submission,
)
from tas_app.notifications import notify_assignment_submitted
from tas_app.pdf_generator import generate_submission_pdf

logger = logging.getLogger(__name__)


class CurieSubmitError(Exception):
    """Mapped to an HTTP error by the submit view. Does not leak internals."""

    def __init__(self, detail: str, status_code: int = 409, extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.extra = extra or {}


def _assignment_type(submission: Submission) -> str | None:
    return submission.template_block.template.template_type.slug


def _is_curie_path(submission: Submission) -> bool:
    return is_curie_eligible(
        global_enabled=curie_enabled(),
        block_enabled=submission.template_block.curie_enabled,
        assignment_type=_assignment_type(submission),
    )


def _feedback_source(submission: Submission) -> str | None:
    from tas_app.curie.policy import feedback_source_for

    return feedback_source_for(submission)


def _current_review(submission: Submission) -> CurieReview | None:
    return submission.curie_reviews.filter(submission_version_number=submission.version_number).first()


def reattempt_baseline(submission: Submission) -> dict | None:
    """Answers from the worksheet attempt the learner was asked to revise."""
    if (
        submission.status not in (Submission.STATUS_DRAFT, Submission.STATUS_REJECTED)
        or _assignment_type(submission) == ASSIGNMENT_TYPE_RESUME
        or not _is_curie_path(submission)
    ):
        return None
    if submission.status == Submission.STATUS_REJECTED:
        saved = submission.tas_submission_versions.filter(
            version_number=submission.version_number,
        ).values_list("form_data", flat=True).first()
        return saved if saved is not None else submission.form_data

    return InstructorFeedbackVersion.objects.filter(
        instructor_feedback__submission=submission,
        instructor_feedback__source=InstructorFeedback.SOURCE_HUMAN,
        status=Submission.STATUS_REJECTED,
        submission_version__isnull=False,
    ).order_by("-version_number").values_list("submission_version__form_data", flat=True).first()


def _comparable_answers(answers: dict) -> dict:
    comparable = {}
    for field, value in answers.items():
        if isinstance(value, str):
            value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
        if value is not None and value != "":
            comparable[field] = value
    return comparable


def _apply_form_data(submission: Submission, form_data: Any, *, required: bool) -> None:
    if form_data is None:
        if required:
            raise CurieSubmitError("form_data is required.", status_code=400)
        return
    if not isinstance(form_data, dict):
        raise CurieSubmitError("form_data must be an object.", status_code=400)
    submission.form_data = form_data


def _bump_to_submitted(submission: Submission, *, pdf=None) -> None:
    submission.status = Submission.STATUS_SUBMITTED
    submission.version_number += 1
    submission.submitted_at = timezone.now()
    if pdf is not None:
        from tas_app.curie.resume_storage import resume_pdf_storage

        submission.pdf = resume_pdf_storage().save(f"{uuid4()}.pdf", pdf)
    submission.save()
    if pdf is None:
        try:
            generate_submission_pdf(submission)
        except Exception as exc:  # noqa: BLE001
            logger.warning("PDF generation failed for submission %s: %s", submission.pk, exc)
    submission.create_version_snapshot(include_pdf=True)


def _legacy_finalize(submission: Submission, form_data: Any) -> Submission:
    if submission.status == Submission.STATUS_APPROVED:
        raise CurieSubmitError("Accepted submissions cannot be resubmitted.")
    if submission.status == Submission.STATUS_SUBMITTED:
        raise CurieSubmitError("This submission is already submitted.")
    _apply_form_data(submission, form_data, required=False)
    _bump_to_submitted(submission)
    notify_assignment_submitted(submission, submission.student)
    return submission


def _curie_conflict_message(submission: Submission, review_status: str | None, feedback_source: str | None) -> str:
    if feedback_source == InstructorFeedback.SOURCE_HUMAN:
        return "CURIE reattempt is not available for human-graded submissions."
    if submission.status == Submission.STATUS_APPROVED:
        return "Accepted submissions cannot be resubmitted."
    if submission.status == Submission.STATUS_SUBMITTED:
        return "This submission is already submitted."
    return "This submission cannot be submitted."


def finalize_curie_submission(submission: Submission, form_data: Any, *, request=None, pdf=None, trigger_id=None) -> Submission:
    try:
        validate_curie_settings(enabled=True)
    except CurieSettingsError as exc:
        logger.error("CURIE submission unavailable due to invalid settings: %s", exc)
        raise CurieSubmitError(
            "Assignment review is temporarily unavailable. Please try again later.",
            status_code=503,
        ) from exc
    reviews = list(submission.curie_reviews.all())
    current = _current_review(submission)
    review_status = current.status if current is not None else None
    feedback_source = _feedback_source(submission)

    if not legal_curie_resubmit(
        submission_status=submission.status,
        review_status=review_status,
        feedback_source=feedback_source,
    ):
        raise CurieSubmitError(_curie_conflict_message(submission, review_status, feedback_source))

    if is_at_attempt_cap(reviews):
        raise CurieSubmitError(
            "Submission attempt cap reached.",
            extra={
                "attempt_count": attempt_count(reviews),
                "max_attempts": MAX_SUBMISSION_ATTEMPTS,
            },
        )

    if isinstance(form_data, dict):
        previous_answers = reattempt_baseline(submission)
        if previous_answers is not None and _comparable_answers(form_data) == _comparable_answers(previous_answers):
            raise CurieSubmitError("Change at least one answer before resubmitting.")

    _apply_form_data(submission, form_data, required=True)
    _bump_to_submitted(submission, pdf=pdf)

    try:
        review = CurieReview.objects.create(
            submission=submission,
            submission_version_number=submission.version_number,
            **({"trigger_id": trigger_id} if trigger_id is not None else {}),
        )
    except IntegrityError:
        raise CurieSubmitError("This submission is already submitted.")
    notify_assignment_submitted(submission, submission.student)
    enqueue_trigger(review, submission, request=request)
    return submission


def submit_student_submission(
    *,
    pk,
    student,
    form_data: Any = None,
    request=None,
) -> Submission:
    """
    Lock the submission row, persist authoritative form_data on the CURIE path,
    then either run the CURIE atomic path or the legacy finalize path.
    """
    with transaction.atomic():
        submission = (
            Submission.objects.select_related("template_block__template__template_type")
            .select_for_update()
            .get(pk=pk, student=student)
        )

        if _is_curie_path(submission):
            return finalize_curie_submission(submission, form_data, request=request)
        return _legacy_finalize(submission, form_data)
