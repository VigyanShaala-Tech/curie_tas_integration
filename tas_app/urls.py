from django.urls import path
from .views import (
    BlockFeedbackOptionsAPIView,
    BlockSubmissionFilterOptionsAPIView,
    CurieReviewCallbackAPIView,
    InstructorFeedbackAPIView,
    LearnerSubmissionDetailAPIView,
    LearnerSubmissionsAPIView,
    RubricsAPIView,
    RubricsDetailView,
    RubricsListView,
    StudentSubmissionCreateAPIView,
    StudentSubmissionDetailAPIView,
    StudentSubmissionPdfAPIView,
    StudentSubmissionPreviewPdfAPIView,
    StudentSubmissionSubmitAPIView,
    StudentSubmissionVersionsAPIView,
    TemplateBlockDetailView,
    TemplateTypesDetailView,
    TemplateTypesListView,
    TemplatesDetailView,
    TemplatesListView,
    WithdrawFeedbackAPIView,
)
from tas_app.curie.attachments import CurieResumePDFAPIView, StaffResumePDFAPIView
from tas_app.curie.resume_api import ResumeAccountLookupAPIView, ResumeReviewLookupAPIView, ResumeStatusAPIView, ResumeSubmissionAPIView
from tas_app.curie.resume_artifacts import ResumeLearnerArtifactAPIView
from tas_app.curie.api import AdminCurieReviewAPIView, StudentCurieReviewAPIView
from tas_app.curie.resume_launch import launch_resume_builder, launch_resume_review

app_name = "tas_app"

urlpatterns = [
    path("resume-builder/<int:block_id>/launch/", launch_resume_builder, name="resume-builder-launch"),
    path("resume-builder/review-link/<uuid:pdf_id>/", launch_resume_review, name="resume-builder-review-link"),
    path("api/v1/template-types/", TemplateTypesListView.as_view(), name="template-types-list"),
    path("api/v1/template-types/<int:pk>/", TemplateTypesDetailView.as_view(), name="template-types-detail"),
    path("api/v1/templates/", TemplatesListView.as_view(), name="templates-list"),
    path("api/v1/templates/<int:pk>/", TemplatesDetailView.as_view(), name="templates-detail"),
    path("api/v1/rubrics/", RubricsListView.as_view(), name="rubrics-list"),
    path("api/v1/rubrics/<int:pk>/", RubricsDetailView.as_view(), name="rubrics-detail"),
    path(
        "api/v1/blocks/<path:usage_key>/templates/",
        TemplateBlockDetailView.as_view(),
        name="block-templates",
    ),
    # Create or update the current student's submission (draft / submit)
    path(
        "api/v1/student-submission/",
        StudentSubmissionCreateAPIView.as_view(),
        name="student-submission-create",
    ),
    path(
        "api/v1/student-submission/<int:pk>/",
        StudentSubmissionDetailAPIView.as_view(),
        name="student-submission-detail",
    ),
    path(
        "api/v1/student-submission/<int:pk>/submit/",
        StudentSubmissionSubmitAPIView.as_view(),
        name="student-submission-submit",
    ),
    path(
        "api/v1/student-submission/<int:pk>/preview-pdf/",
        StudentSubmissionPreviewPdfAPIView.as_view(),
        name="student-submission-preview-pdf",
    ),
    path(
        "api/v1/student-submission/<int:pk>/pdf/",
        StudentSubmissionPdfAPIView.as_view(),
        name="student-submission-pdf",
    ),
    path(
        "api/v1/student-submission/<int:pk>/versions/",
        StudentSubmissionVersionsAPIView.as_view(),
        name="student-submission-versions",
    ),
    path(
        "api/v1/student-submission/<int:pk>/curie-review/",
        StudentCurieReviewAPIView.as_view(),
        name="student-curie-review",
    ),
    # Instructor: List ALL submissions for a given usage_key (block)
    path(
        "api/v1/block/<path:usage_key>/submissions/filter-options/",
        BlockSubmissionFilterOptionsAPIView.as_view(),
        name="block-submissions-filter-options",
    ),
    path(
        "api/v1/block/<path:usage_key>/submissions/",
        LearnerSubmissionsAPIView.as_view(),
        name="block-submissions-list",
    ),
    # Instructor: Retrieve details of a specific learner submission (for assessment)
    path(
        "api/v1/submissions/<int:pk>/",
        LearnerSubmissionDetailAPIView.as_view(),
        name="submission-detail",
    ),
    # Instructor: Get rubrics for a given template block (pk is TemplateBlock id)
    path(
        "api/v1/block/<path:usage_key>/rubrics/",
        RubricsAPIView.as_view(),
        name="block-rubrics",
    ),
    path(
        "api/v1/block/<path:usage_key>/feedback-options/",
        BlockFeedbackOptionsAPIView.as_view(),
        name="block-feedback-options",
    ),
    # Instructor: Submit feedback for a specific learner submission (assess + feedback)
    path(
        "api/v1/submissions/<int:pk>/curie-review/",
        AdminCurieReviewAPIView.as_view(),
        name="admin-curie-review",
    ),
    path(
        "api/v1/submissions/<int:pk>/feedback/",
        InstructorFeedbackAPIView.as_view(),
        name="submission-feedback",
    ),
    # Instructor: Withdraw finalized feedback so it can be edited and resubmitted
    path(
        "api/v1/submissions/<int:pk>/feedback/withdraw/",
        WithdrawFeedbackAPIView.as_view(),
        name="submission-feedback-withdraw",
    ),
    path("api/v1/resume-builder/<int:block_id>/lookup/", ResumeAccountLookupAPIView.as_view()),
    path("api/v1/resume-builder/<int:block_id>/recover/", ResumeReviewLookupAPIView.as_view()),
    path("api/v1/resume-builder/<int:block_id>/submit/", ResumeSubmissionAPIView.as_view()),
    path("api/v1/resume-builder/status/", ResumeStatusAPIView.as_view()),
    path("api/v1/resume-builder/artifact/", ResumeLearnerArtifactAPIView.as_view()),
    path("api/v1/resume-builder/staff-pdf/<str:token>/", StaffResumePDFAPIView.as_view()),
    path(
        "api/v1/curie/reviews/<uuid:trigger_id>/resume-pdf/",
        CurieResumePDFAPIView.as_view(),
        name="curie-resume-pdf",
    ),
    path(
        "api/v1/curie/reviews/<uuid:trigger_id>/callback/",
        CurieReviewCallbackAPIView.as_view(),
        name="curie-review-callback",
    ),
]
