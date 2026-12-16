"""Serve the immutable submitted Resume PDF to the CURIE service."""

from typing import ClassVar
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.http import FileResponse
from django.views.decorators.clickjacking import xframe_options_exempt
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.views import APIView

from tas_app.curie.callback import header_secret_matches
from tas_app.curie.constants import ASSIGNMENT_TYPE_RESUME
from tas_app.curie.resume_storage import (
    CURIE_PDF_TOKEN_HEADER,
    STAFF_LINK_SALT,
    curie_resume_pdf_token_matches,
    resume_pdf_storage,
)
from tas_app.models import CurieReview, SubmissionVersion


class ResumePDFContentNegotiation(DefaultContentNegotiation):
    def select_renderer(self, request, renderers, format_suffix=None):
        # The FileResponse serves the PDF directly. The renderer handles API errors.
        return renderers[0], renderers[0].media_type


class CurieResumePDFAPIView(APIView):
    authentication_classes: ClassVar = []
    permission_classes: ClassVar = []
    content_negotiation_class = ResumePDFContentNegotiation

    def get(self, request, trigger_id):
        token = request.query_params.get("token", request.headers.get(CURIE_PDF_TOKEN_HEADER))
        if token is not None:
            authorized = curie_resume_pdf_token_matches(token, trigger_id)
        else:
            # Allow already-frozen packets that still carry the original PDF URL.
            authorized = header_secret_matches(request)
        if not authorized:
            raise PermissionDenied("Invalid CURIE service credentials.")
        review = CurieReview.objects.filter(trigger_id=trigger_id).first()
        if not review or (review.trigger_payload or {}).get("assignment_type") != ASSIGNMENT_TYPE_RESUME:
            raise NotFound("Resume PDF not found.")
        version = SubmissionVersion.objects.filter(
            submission_id=review.submission_id,
            version_number=review.submission_version_number,
        ).first()
        return _resume_pdf_response(version, as_attachment=True)


def _resume_pdf_response(version, *, as_attachment, filename="resume.pdf"):
    if not version or not version.pdf:
        raise NotFound("Resume PDF not found.")
    try:
        pdf = resume_pdf_storage().open(version.pdf.name, "rb")
    except FileNotFoundError as exc:
        raise NotFound("Resume PDF not found.") from exc
    response = FileResponse(pdf, as_attachment=as_attachment, filename=filename, content_type="application/pdf")
    response["Cache-Control"] = "private, no-store"
    return response


class StaffResumePDFAPIView(APIView):
    """Read a short-lived preview URL issued through the staff-only submission API."""

    authentication_classes: ClassVar = []
    permission_classes: ClassVar = []
    content_negotiation_class = ResumePDFContentNegotiation

    @xframe_options_exempt
    def get(self, request, token):
        try:
            claims = signing.loads(token, salt=STAFF_LINK_SALT, max_age=900)
        except signing.BadSignature as exc:
            raise NotFound("Resume preview link is expired or invalid.") from exc
        version = SubmissionVersion.objects.filter(
            submission_id=claims["submission"],
            version_number=claims["version"],
            submission__template_block__template__template_type__slug=ASSIGNMENT_TYPE_RESUME,
        ).first()
        response = _resume_pdf_response(version, as_attachment=False)
        mfe = urlsplit(getattr(settings, "TAS_MICROFRONTEND_URL", "") or "")
        frame_ancestors = ["'self'"]
        if mfe.scheme in {"http", "https"} and mfe.hostname and not (mfe.username or mfe.password):
            frame_ancestors.append(f"{mfe.scheme}://{mfe.netloc}")
        response["Content-Security-Policy"] = f"frame-ancestors {' '.join(frame_ancestors)}"
        return response
