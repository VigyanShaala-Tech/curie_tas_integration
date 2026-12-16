"""Give learners access to the submitted CV after an LMS ownership check."""

import json
import re
from copy import copy

import bleach
from django.contrib.auth.models import AnonymousUser
from django.core import signing
from django.http import QueryDict
from openedx.core.djangoapps.user_authn.views.login import login_user
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from tas_app.curie.attachments import ResumePDFContentNegotiation, _resume_pdf_response
from tas_app.curie.constants import ASSIGNMENT_TYPE_RESUME
from tas_app.curie.resume_api import (
    STATUS_SALT,
    ResumeBuilderAPIView,
    _can_edit_cv,
    _published_feedback,
    _read_token,
)
from tas_app.curie.resume_launch import learner_can_launch, resume_builder_destination
from tas_app.models import CurieReview, SubmissionVersion

CV_ACCESS_SALT = "tas.resume.learner-cv"
CV_ACTIONS = ("pdf", "edit")


def _resume_review(trigger_id):
    return CurieReview.objects.select_related(
        "submission__student", "submission__template_block__template__template_type"
    ).filter(
        trigger_id=trigger_id,
        trigger_payload__assignment_type=ASSIGNMENT_TYPE_RESUME,
    ).first()


def _authorize_cv(request, review):
    learner = review.submission.student
    password = request.data.get("password")
    if not isinstance(password, str) or not password or len(password) > 4096:
        raise PermissionDenied("Enter your LMS password to open your CV.")

    # Reuse the native LMS login rules, including identity policy and rate limits.
    # Use a separate request and discard its session. Builder only needs a CV token.
    login_request = copy(request._request)
    login_request.POST = QueryDict(mutable=True)
    login_request.POST.update({"email": learner.email, "password": password})
    login_request.session = type(request._request.session)()
    login_request.user = AnonymousUser()
    try:
        result = login_user(login_request)
        if result.status_code == 429:
            return Response(
                {"detail": "Too many attempts. Try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Cache-Control": "private, no-store"},
            )
        verified = (
            result.status_code == 200
            and json.loads(result.content).get("success") is True
            and login_request.user.pk == learner.pk
        )
    finally:
        login_request.session.flush()
    if not verified:
        raise PermissionDenied("Your LMS password could not be verified.")
    token = signing.dumps({"trigger": str(review.trigger_id), "learner": learner.pk}, salt=CV_ACCESS_SALT)
    return Response({"cv_token": token}, headers={"Cache-Control": "private, no-store"})


def _safe_rich_text(text):
    return bleach.clean(
        text if isinstance(text, str) else "",
        tags={"p", "br", "ul", "ol", "li", "strong", "em", "b", "i", "u"},
        attributes={},
        strip=True,
    )


def _editable_cv(snapshot):
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("personalInfo"), dict):
        raise NotFound("The editable CV is unavailable.")
    contact = {key: value for key, value in snapshot["personalInfo"].items() if isinstance(value, str)}
    contact["summary"] = _safe_rich_text(contact.get("summary"))
    data = {"personalInfo": contact}
    for section in ("education", "experience", "skills", "projects", "achievements", "awards", "certifications", "publications"):
        entries = snapshot.get(section)
        data[section] = []
        if isinstance(entries, list):
            for entry in entries:
                if isinstance(entry, dict):
                    row = {key: value for key, value in entry.items() if isinstance(value, (str, bool))}
                    if "description" in row:
                        row["description"] = _safe_rich_text(row["description"])
                    data[section].append(row)
    return data


def _submitted_pdf_filename(snapshot):
    contact = snapshot.get("personalInfo") if isinstance(snapshot, dict) else None
    full_name = contact.get("fullName") if isinstance(contact, dict) else None
    if not isinstance(full_name, str):
        return "submitted-cv.pdf"
    safe_name = re.sub(r'[<>:"/\\|?*]', "", full_name)
    safe_name = "".join(char for char in safe_name if char.isprintable() or char.isspace())
    name = "_".join(safe_name.split()).strip("._")
    return f"{name}_Resume.pdf" if name else "submitted-cv.pdf"


class ResumeLearnerArtifactAPIView(ResumeBuilderAPIView):
    content_negotiation_class = ResumePDFContentNegotiation

    def post(self, request):
        review_claim = _read_token(request.data.get("status_token"), STATUS_SALT, 7 * 24 * 3600)
        action = request.data.get("action")
        review = _resume_review(review_claim["trigger"])
        if not review:
            raise NotFound("Submitted CV not found.")
        submission = review.submission
        if not resume_builder_destination(submission.template_block) or not learner_can_launch(
            submission.student, submission.template_block
        ):
            raise NotFound("Submitted CV not found.")
        if action == "authorize":
            return _authorize_cv(request, review)
        access = _read_token(request.data.get("cv_token"), CV_ACCESS_SALT, 15 * 60)
        if access["trigger"] != review_claim["trigger"] or access["learner"] != submission.student_id or action not in CV_ACTIONS:
            raise PermissionDenied("This CV belongs to a different review.")
        if action == "edit" and not _can_edit_cv(review, _published_feedback(review)):
            raise PermissionDenied("Your instructor must approve the review before you can edit a copy.")
        version = SubmissionVersion.objects.filter(
            submission=submission, version_number=review.submission_version_number,
        ).first()
        if action == "pdf":
            filename = _submitted_pdf_filename(version.form_data if version else None)
            return _resume_pdf_response(version, as_attachment=False, filename=filename)
        if not version:
            raise NotFound("The editable CV is unavailable.")
        return Response(_editable_cv(version.form_data), headers={"Cache-Control": "private, no-store"})
