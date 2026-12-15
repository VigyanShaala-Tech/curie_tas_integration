from unittest import TestCase

from tas_app.curie.resume_fields import resume_field_errors


def snapshot():
    return {
        "personalInfo": {
            "fullName": "Asha Rao", "email": "asha@example.com", "phone": "9876543210",
            "location": "Pune", "summary": "<p>Student looking for a research internship.</p>",
        },
        "education": [
            {"degree": "Class 12", "field": "Science", "school": "School", "location": "Pune",
             "gpa": "100.00", "scoreType": "percentage"},
            {"degree": "B.Sc.", "field": "Physics", "school": "College", "location": "Pune", "current": True},
        ],
        "skills": [{"name": "Python"}, {"name": "Writing"}],
        "projects": [{"name": "Research project"}],
        "publications": [{"title": "A paper", "journal": "College magazine", "authors": ""}],
    }


class ResumeFieldValidationTest(TestCase):
    def test_valid_resume_with_ongoing_studies_and_sole_author(self):
        self.assertEqual(resume_field_errors(snapshot()), {})

    def test_scores_require_plain_decimals_with_inclusive_percentage_bounds(self):
        for value, score_type in [
            ("8e0", "gpa"), ("8%", "percentage"), ("8/10", "gpa"),
            ("0", "gpa"), ("10.0000", "gpa"), ("100.01", "percentage"), ("", "percentage"),
        ]:
            with self.subTest(value=value, score_type=score_type):
                data = snapshot()
                data["education"][0].update(gpa=value, scoreType=score_type, current=True)
                self.assertIn("education.0.gpa", resume_field_errors(data))
        data = snapshot()
        data["education"][0]["gpa"] = "0"
        self.assertEqual(resume_field_errors(data), {})
        data["education"][1]["current"] = False
        self.assertIn("education.1.gpa", resume_field_errors(data))

    def test_visible_characters_per_point_and_per_tool(self):
        data = snapshot()
        project = data["projects"][0]
        point = "&amp;" * 600
        project.update(description=f"<ul><li>{point}</li><li>{'😀' * 600}</li></ul>",
                       technologies=f"{'x' * 30}, {'y' * 30}")
        self.assertEqual(resume_field_errors(data), {})
        project["description"] += f"<p>{point}x</p>"
        project["technologies"] += "y"
        self.assertEqual(set(resume_field_errors(data)), {"projects.0.description", "projects.0.technologies"})

    def test_required_text_skills_and_normalized_link_length(self):
        data = snapshot()
        data["personalInfo"].update(summary="<p><br>&nbsp;</p>", website=f"example.com/{'x' * 131}")
        data["projects"][0]["name"] = ""
        data["publications"][0].pop("authors")
        data["skills"].pop()
        self.assertEqual(set(resume_field_errors(data)), {
            "summary", "website", "projects.0.name", "publications.0.authors", "skills",
        })
