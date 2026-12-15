from django.test import SimpleTestCase

from tas_app.curie.resume_contacts import resume_contact_errors


class ResumeContactValidationTest(SimpleTestCase):
    def test_required_contact_details_and_optional_https_links(self):
        contact = {
            "email": "learner+cv@example.com",
            "phone": "+91 (98765) 43210",
            "linkedin": "linkedin.com/in/learner",
            "website": "https://github.com/learner",
        }
        snapshot = {"personalInfo": contact, "publications": [{"link": "doi.org/10.1234/example"}]}
        self.assertEqual(resume_contact_errors(snapshot), {})
        self.assertEqual(resume_contact_errors({"personalInfo": {
            "email": contact["email"], "phone": "98765 43210",
        }}), {})

    def test_rejects_malformed_contacts_and_links(self):
        snapshot = {
            "personalInfo": {
                "email": "learner@@example.com",
                "phone": "12hello34",
                "linkedin": "https://linkedin.com.example.com/in/learner",
                "website": "http://github.com/learner",
            },
            "publications": [{"link": "javascript:alert(1)"}],
        }
        self.assertEqual(set(resume_contact_errors(snapshot)), {
            "email", "phone", "linkedin", "website", "publications.0.link",
        })

    def test_rejects_wrong_linkedin_path_and_ambiguous_urls(self):
        contact = {"email": "learner@example.com", "phone": "9876543210"}
        for bad_link in ("https://linkedin.com/company/example", "https://@linkedin.com/in/learner"):
            with self.subTest(link=bad_link):
                self.assertIn("linkedin", resume_contact_errors({"personalInfo": {**contact, "linkedin": bad_link}}))
        for bad_link in ("https:///example.com", "https://example.com:99999", "example.com/%bad%ZZ"):
            with self.subTest(link=bad_link):
                self.assertIn("website", resume_contact_errors({"personalInfo": {**contact, "website": bad_link}}))
