from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from django.core import signing
from django.http import Http404
from django.middleware.clickjacking import XFrameOptionsMiddleware
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory

from tas_app.curie.attachments import CurieResumePDFAPIView, StaffResumePDFAPIView
from tas_app.curie.resume_launch import launch_resume_review
from tas_app.curie.resume_storage import STAFF_LINK_SALT, curie_resume_pdf_url


@override_settings(CURIE_AUTH_HEADER_NAME="X-Curie-Shared-Secret", CURIE_SHARED_SECRET="test-secret")
class CurieResumePDFTest(SimpleTestCase):
    def setUp(self):
        self.trigger_id = uuid4()
        base = f"https://tas.example/tas/api/v1/curie/reviews/{self.trigger_id}/"
        self.pdf_url = urlsplit(curie_resume_pdf_url(base + "callback/", self.trigger_id))
        self.token = parse_qs(self.pdf_url.query)["token"][0]
        self.factory = APIRequestFactory()

    def get(self, trigger_id=None, query=None, **headers):
        request = self.factory.get(self.pdf_url.path, query, HTTP_ACCEPT="application/pdf", **headers)
        return CurieResumePDFAPIView.as_view()(request, trigger_id=trigger_id or self.trigger_id)

    def test_rejects_missing_tampered_cross_review_and_expired_tokens(self):
        self.assertEqual(self.get().status_code, 403)
        self.assertEqual(self.get(query={"token": self.token + "x"}).status_code, 403)
        self.assertEqual(self.get(trigger_id=uuid4(), query={"token": self.token}).status_code, 403)
        with patch("django.core.signing.time.time", return_value=0):
            expired_url = curie_resume_pdf_url(self.pdf_url.path.removesuffix("resume-pdf/") + "callback/", self.trigger_id)
        expired = parse_qs(urlsplit(expired_url).query)["token"][0]
        self.assertEqual(self.get(query={"token": expired}).status_code, 403)

    @patch("tas_app.curie.attachments.resume_pdf_storage")
    @patch("tas_app.curie.attachments.SubmissionVersion.objects")
    @patch("tas_app.curie.attachments.CurieReview.objects")
    def test_serves_frozen_pdf_with_pdf_accept_header(self, reviews, versions, storage):
        reviews.filter.return_value.first.return_value = SimpleNamespace(
            trigger_payload={"assignment_type": "resume"}, submission_id=10, submission_version_number=2,
        )
        versions.filter.return_value.first.return_value = SimpleNamespace(
            pdf=SimpleNamespace(name="version-2.pdf"),
        )
        credential_options = [
            ({"token": self.token}, {}),
            (None, {"HTTP_X_TAS_RESUME_PDF_TOKEN": self.token}),
            (None, {"HTTP_X_CURIE_SHARED_SECRET": "test-secret"}),
        ]
        for query, headers in credential_options:
            with self.subTest(query=bool(query), headers=tuple(headers)):
                storage.return_value.open.return_value = BytesIO(b"%PDF-1.4")
                response = self.get(query=query, **headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["Content-Type"], "application/pdf")
                self.assertEqual(response.headers["Cache-Control"], "private, no-store")
                self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4")
                response.close()
        versions.filter.assert_called_with(submission_id=10, version_number=2)
        storage.return_value.open.assert_called_with("version-2.pdf", "rb")


class StaffResumePDFTest(SimpleTestCase):
    def get(self, token):
        request = APIRequestFactory().get("/tas/resume/preview/", HTTP_ACCEPT="application/pdf")
        view = StaffResumePDFAPIView.as_view()
        return XFrameOptionsMiddleware(lambda req: view(req, token=token))(request)

    @override_settings(TAS_MICROFRONTEND_URL="https://assignments.example:8443/tas/")
    @patch("tas_app.curie.attachments.resume_pdf_storage")
    @patch("tas_app.curie.attachments.SubmissionVersion.objects")
    def test_signed_pdf_allows_inline_preview_in_the_configured_instructor_origin(self, versions, storage):
        versions.filter.return_value.first.return_value = SimpleNamespace(
            pdf=SimpleNamespace(name="version-2.pdf"),
        )
        storage.return_value.open.return_value = BytesIO(b"%PDF-1.4")
        token = signing.dumps({"submission": 10, "version": 2}, salt=STAFF_LINK_SALT)
        response = self.get(token)
        self.addCleanup(response.close)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Content-Disposition"], 'inline; filename="resume.pdf"')
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(
            response["Content-Security-Policy"],
            "frame-ancestors 'self' https://assignments.example:8443",
        )
        self.assertNotIn("X-Frame-Options", response)
        self.assertEqual(b"".join(response.streaming_content), b"%PDF-1.4")
        versions.filter.assert_called_once_with(
            submission_id=10, version_number=2,
            submission__template_block__template__template_type__slug="resume",
        )

    def test_rejects_invalid_and_expired_preview_links(self):
        with patch("django.core.signing.time.time", return_value=0):
            token = signing.dumps({"submission": 10, "version": 2}, salt=STAFF_LINK_SALT)
        self.assertEqual(self.get(token).status_code, 404)
        self.assertEqual(self.get("invalid").status_code, 404)


@override_settings(TAS_RESUME_BUILDER_BLOCK_ID=27)
class LearnerResumeReviewLinkTest(SimpleTestCase):
    @patch("tas_app.curie.resume_launch.learner_can_launch", return_value=True)
    @patch("tas_app.curie.resume_launch.resume_builder_destination", return_value="https://builder.example/")
    @patch("tas_app.curie.resume_launch.get_object_or_404")
    def test_native_pdf_link_redirects_owner_to_builder_review(self, find_version, destination, can_launch):
        block = SimpleNamespace(pk=27)
        find_version.return_value = SimpleNamespace(submission=SimpleNamespace(template_block=block))
        request = APIRequestFactory().get("/")
        request.user = SimpleNamespace(is_authenticated=True, is_active=True)
        pdf_id = uuid4()

        response = launch_resume_review(request, pdf_id)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://builder.example/review")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(find_version.call_args.kwargs, {
            "pdf": f"{pdf_id}.pdf",
            "submission__student": request.user,
            "submission__template_block_id": 27,
        })
        destination.assert_called_once_with(block)
        can_launch.assert_called_once_with(request.user, block)

    @patch("tas_app.curie.resume_launch.get_object_or_404")
    def test_anonymous_link_does_not_look_up_pdf(self, find_version):
        request = APIRequestFactory().get("/")
        request.user = SimpleNamespace(is_authenticated=False)
        with self.assertRaises(Http404):
            launch_resume_review(request, uuid4())
        find_version.assert_not_called()
