"""Launch the hosted Resume Builder for an enrolled Open edX learner."""
from urllib.parse import urlsplit

from common.djangoapps.student.models import CourseEnrollment
from django.conf import settings
from django.http import Http404, HttpResponseForbidden, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from tas_app.curie.constants import ASSIGNMENT_TYPE_RESUME
from tas_app.curie.settings import curie_enabled
from tas_app.models import SubmissionVersion, TemplateBlock


def resume_builder_destination(block):
    if (
        not curie_enabled()
        or block.pk != getattr(settings, "TAS_RESUME_BUILDER_BLOCK_ID", None)
        or not block.curie_enabled
        or block.template.template_type.slug != ASSIGNMENT_TYPE_RESUME
    ):
        return None
    destination = getattr(settings, "TAS_RESUME_BUILDER_URL", "")
    url = urlsplit(destination)
    if url.scheme == "https" and url.hostname and not url.username and not url.password:
        return destination
    return None


def learner_can_launch(user, block):
    return user.is_authenticated and user.is_active and CourseEnrollment.is_enrolled(user, block.course_key)


def resume_builder_launch_path(user, block):
    if resume_builder_destination(block) and learner_can_launch(user, block):
        return reverse("tas_app:resume-builder-launch", kwargs={"block_id": block.pk})
    return None


@require_GET
@never_cache
def launch_resume_builder(request, block_id):
    block = get_object_or_404(TemplateBlock.objects.select_related("template__template_type"), pk=block_id)
    destination = resume_builder_destination(block)
    if not destination:
        raise Http404
    if not learner_can_launch(request.user, block):
        return HttpResponseForbidden("You must be signed in and enrolled in this assignment.")
    response = HttpResponseRedirect(destination)
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@require_GET
@never_cache
def launch_resume_review(request, pdf_id):
    """Resolve the native View Assignment link without publishing the private PDF."""
    if not request.user.is_authenticated or not request.user.is_active:
        raise Http404
    version = get_object_or_404(
        SubmissionVersion.objects.select_related("submission__template_block__template__template_type"),
        pdf=f"{pdf_id}.pdf",
        submission__student=request.user,
        submission__template_block_id=getattr(settings, "TAS_RESUME_BUILDER_BLOCK_ID", None),
    )
    block = version.submission.template_block
    destination = resume_builder_destination(block)
    if not destination or not learner_can_launch(request.user, block):
        raise Http404
    url = urlsplit(destination)
    review_path = f"{url.path.rstrip('/')}/review"
    response = HttpResponseRedirect(url._replace(path=review_path, query="", fragment="").geturl())
    response["Referrer-Policy"] = "no-referrer"
    return response

