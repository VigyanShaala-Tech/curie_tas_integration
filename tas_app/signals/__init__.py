"""
Django signals emitted by tas_app.

Consumers outside this package (e.g. ``rule_engine_app`` in
vigyanshaala-custom-extensions, which turns these into learner notifications)
import the signal objects from here, so keep this module free of model /
view imports to avoid app-loading cycles. Receivers that live inside tas_app
are in ``handlers.py`` and wired from ``apps.py::ready()``.
"""

from django.dispatch import Signal

# Fired once a learner finalizes a submission (status -> "submitted"), after
# the row and its version snapshot are committed. Not fired for draft saves,
# nor when an instructor withdraws feedback (that path also sets status back
# to "submitted", but it is the instructor's action, not a learner submission).
#
# Sent via ``transaction.on_commit`` + ``send_robust`` from
# ``tas_app.notifications.notify_assignment_submitted`` -- a failing receiver is
# logged and never breaks the submit request.
#
# kwargs:
#   submission (tas_app.models.Submission) -- the finalized submission
#   user       (django.contrib.auth.User)  -- the submitting learner
assignment_submitted = Signal()

# Fired when a teacher or CURIE finalizes the review of a submission as
# accepted ("approved") or sent back for a reattempt ("rejected"), after the
# feedback and submission status are committed. Fired again when a withdrawn
# review is finalized again. Not fired for pending (draft) feedback saves.
#
# Sent via ``transaction.on_commit`` + ``send_robust`` from
# ``tas_app.notifications.notify_assignment_reviewed`` -- a failing receiver is
# logged and never breaks the review request.
#
# kwargs:
#   submission    (tas_app.models.Submission)         -- the reviewed submission
#   feedback      (tas_app.models.InstructorFeedback) -- its feedback (status, comment, rubrics)
#   reviewer      (django.contrib.auth.User | None)   -- None for automatic CURIE publication
#   earned        (number) -- rubric marks awarded (current rubric, see ``calculate_score``)
#   max_possible  (number) -- rubric maximum; 0 when the assignment has no rubric
assignment_reviewed = Signal()
