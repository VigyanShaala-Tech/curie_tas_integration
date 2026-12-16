"""Manual CURIE enablement for assignments created through TAS Studio in UAT."""

import json
from types import SimpleNamespace

from django.test import TestCase
from opaque_keys.edx.keys import CourseKey, UsageKey
from webob import Request

from tas_app.models import TemplateBlock
from tas_app.tests.test_models import TemplateFactory, TemplateTypeFactory, UserFactory
from tas_xblock.tas import TASXBlock


class StudioCurieEnablementTest(TestCase):
    def setUp(self):
        self.user = UserFactory()
        self.course_key = CourseKey.from_string("course-v1:edX+DemoX+2026_T1")

    def _save(self, *, template, block_id):
        usage_key = UsageKey.from_string(f"block-v1:edX+DemoX+2026_T1+type@tas+block@{block_id}")
        xblock = SimpleNamespace(
            runtime=SimpleNamespace(user_id=self.user.pk),
            location=usage_key,
            course_id=self.course_key,
            template=template.pk,
            template_type=template.template_type_id,
            display_name="Template Based Assignment",
            instructions="Complete the assignment.",
            rubric_id=None,
        )
        request = Request.blank("/", method="POST", content_type="application/json", body=b"{}")
        response = TASXBlock.save_studio(xblock, request)
        self.assertEqual(json.loads(response.body), {"result": "success"})
        return TemplateBlock.objects.get(usage_key=usage_key, course_key=self.course_key)

    def test_new_assignments_require_manual_opt_in(self):
        for name, slug in (
            ("SWOT", "swot"),
            ("Career Vision Board", "career-vision-board"),
            ("Career Planner", "career-planner"),
            ("Career Exploration", "career-exploration"),
            ("Essay", "essay"),
        ):
            with self.subTest(slug=slug):
                template = TemplateFactory(template_type=TemplateTypeFactory(name=name, slug=slug))
                block = self._save(template=template, block_id=slug)
                self.assertFalse(block.curie_enabled)

    def test_studio_resave_preserves_manual_flag(self):
        template = TemplateFactory(template_type=TemplateTypeFactory(name="SWOT", slug="swot"))
        block = self._save(template=template, block_id="swot")

        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                block.curie_enabled = enabled
                block.save(update_fields=["curie_enabled"])

                resaved = self._save(template=template, block_id="swot")

                self.assertEqual(resaved.pk, block.pk)
                self.assertEqual(resaved.curie_enabled, enabled)
