"""Private media storage and signed links for Resume Builder submissions."""

import hmac
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings
from django.core import signing
from django.core.exceptions import ImproperlyConfigured
from django.core.files.storage import FileSystemStorage

from tas_app.curie.settings import max_wait_seconds

STAFF_LINK_SALT = "tas.resume.staff-pdf"
CURIE_LINK_SALT = "tas.resume.curie-pdf"
CURIE_PDF_TOKEN_HEADER = "X-TAS-Resume-PDF-Token"


def curie_resume_pdf_url(callback_url, trigger_id):
    token = signing.TimestampSigner(salt=CURIE_LINK_SALT).sign(str(trigger_id))
    query = urlencode({"token": token})
    return f"{callback_url.removesuffix('callback/')}resume-pdf/?{query}"


def curie_resume_pdf_token_matches(token, trigger_id):
    # Keep the frozen link valid for the full review window and trigger retries.
    max_age = max(3600, max_wait_seconds() + 600)
    try:
        value = signing.TimestampSigner(salt=CURIE_LINK_SALT).unsign(token, max_age=max_age)
    except signing.BadSignature:
        return False
    return hmac.compare_digest(value, str(trigger_id))


def resume_pdf_storage():
    configured = getattr(settings, "TAS_RESUME_PRIVATE_MEDIA_ROOT", "")
    if not configured:
        raise ImproperlyConfigured("TAS_RESUME_PRIVATE_MEDIA_ROOT must be configured.")
    location = Path(configured).resolve()
    public_media = Path(settings.MEDIA_ROOT).resolve()
    if location.is_relative_to(public_media):
        raise ImproperlyConfigured("Resume PDF storage must sit outside public MEDIA_ROOT.")
    return FileSystemStorage(location=location)


def staff_resume_pdf_url(request, submission, version):
    token = signing.dumps({"submission": submission.pk, "version": version}, salt=STAFF_LINK_SALT)
    return request.build_absolute_uri(f"/tas/api/v1/resume-builder/staff-pdf/{token}/")
