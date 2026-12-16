"""Publish the existing TAS lifecycle signals after each committed transition."""

import logging

from django.db import transaction

from tas_app.models import Submission
from tas_app.signals import assignment_reviewed, assignment_submitted
from tas_app.utils.rubric_scoring import calculate_score

logger = logging.getLogger(__name__)


def notify_assignment_reviewed(submission, feedback, reviewer):
    """
    Emit ``assignment_reviewed`` for a review just finalized as accepted or rejected.

    Same guarantees as ``_notify_assignment_submitted``: sent after commit, and a failing
    receiver can never turn a successful review into a 500. The rubric score is worked out
    here (current rubric, like the grade pushed to the LMS) so receivers need no TAS scoring.
    """
    template_block = getattr(submission, "template_block", None)
    rubric = getattr(template_block, "rubric", None) if template_block else None
    earned, max_possible = calculate_score(feedback.rubrics, rubric.criteria) if rubric else (0, 0)

    def _send():
        try:
            responses = assignment_reviewed.send_robust(
                sender=Submission,
                submission=submission,
                feedback=feedback,
                reviewer=reviewer,
                earned=earned,
                max_possible=max_possible,
            )
        except Exception:
            logger.exception("assignment_reviewed signal failed for submission %s", submission.pk)
            return
        for receiver, response in responses:
            if isinstance(response, Exception):
                logger.error(
                    "assignment_reviewed receiver %s failed for submission %s: %s",
                    getattr(receiver, "__qualname__", receiver),
                    submission.pk,
                    response,
                    exc_info=(type(response), response, response.__traceback__),
                )
        logger.info(
            "assignment_reviewed fired: submission_id=%s status=%s reviewer_id=%s",
            submission.pk,
            feedback.status,
            getattr(reviewer, "id", None),
        )

    transaction.on_commit(_send)


def notify_assignment_submitted(submission, user):
    """
    Emit ``assignment_submitted`` for a submission the learner just finalized.

    Deferred to ``transaction.on_commit`` so receivers (which may send email /
    push through the rule engine) only ever see the committed row; outside an
    atomic block Django runs the callback immediately. ``send_robust`` plus the
    try/except guarantee a misbehaving receiver can never turn a successful
    submission into a 500.
    """

    def _send():
        try:
            responses = assignment_submitted.send_robust(sender=Submission, submission=submission, user=user)
        except Exception:
            logger.exception("assignment_submitted signal failed for submission %s", submission.pk)
            return
        for receiver, response in responses:
            if isinstance(response, Exception):
                logger.error(
                    "assignment_submitted receiver %s failed for submission %s: %s",
                    getattr(receiver, "__qualname__", receiver),
                    submission.pk,
                    response,
                    exc_info=(type(response), response, response.__traceback__),
                )
        logger.info("assignment_submitted fired: submission_id=%s user_id=%s", submission.pk, user.id)

    transaction.on_commit(_send)
