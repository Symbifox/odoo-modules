from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class CertificateLookupHttpCase(HttpCase):
    """The page to type a number in (/certificat, /certificate) and the
    address people guess (/certifications)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fr = cls.env["res.lang"]._activate_lang("fr_CA")
        survey = cls.env["survey.survey"].create({
            "title": "Lookup Course",
            "certification": True,
            "scoring_type": "scoring_without_answers",
            "scoring_success_min": 0,
            "users_login_required": True,
            "certification_report_layout": "bf_brand",
        })
        partner = cls.env["res.partner"].create({
            "name": "Laurette Saisie", "email": "laurette@example.test",
            "lang": "en_US",
        })
        cls.user_input = cls.env["survey.user_input"].create({
            "survey_id": survey.id, "partner_id": partner.id,
        })
        cls.user_input._mark_done()
        cls.env.flush_all()
        cls.code = cls.user_input.bf_certificate_code
        cls.dashed = "-".join(cls.code[i:i + 4] for i in range(0, 12, 4))

    def _get(self, url, **kw):
        return self.url_open(url, allow_redirects=False, **kw)

    def _location(self, resp):
        """The Location header as sent. Relative in practice ("/certificat");
        an absolute one is reduced to its path only on this test's own host,
        so "https://evil.example/certificat" never passes for "/certificat"."""
        loc = resp.headers.get("Location", "")
        base = self.base_url()
        return loc[len(base):] if loc.startswith(base + "/") else loc

    def _set_default_lang(self, code):
        """Make `code` the default language: the website's when the website
        module is installed (the company then says the other language, so
        the website must win), the company's otherwise."""
        lang = self.env["res.lang"]._activate_lang(code)
        other = "fr_CA" if code.startswith("en") else "en_US"
        company = self.env.ref("base.public_user").company_id
        if "website" in self.env:
            self.env["website"].search([]).write({
                "language_ids": [(4, lang.id)], "default_lang_id": lang.id,
            })
            self.env["res.lang"]._activate_lang(other)
            company.partner_id.lang = other
        else:
            company.partner_id.lang = code
        self.env.flush_all()

    # -- the form ---------------------------------------------------------

    def test_form_without_number(self):
        resp = self._get("/certificate")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertIn('action="/certificate"', resp.text)
        self.assertIn('name="code"', resp.text)
        self.assertIn("Verify a certificate", resp.text)
        # the form alone: neither verdict is shown
        self.assertNotIn("authentic", resp.text)
        self.assertNotIn("No certificate matches", resp.text)

    def test_form_language_follows_route(self):
        if not self.fr:
            self.skipTest("fr_CA cannot be activated")
        resp = self._get("/certificat")
        self.assertEqual(resp.status_code, 200)
        self.assertIn('action="/certificat"', resp.text)
        self.assertIn('lang="fr"', resp.text)
        self.assertIn("Vérifier une attestation", resp.text)
        self.assertNotIn("Verify a certificate", resp.text)
        # and /certificate, which starts with "/certificat", stays English
        resp = self._get("/certificate")
        self.assertIn('lang="en"', resp.text)
        self.assertNotIn("Vérifier une attestation", resp.text)

    def test_empty_submission_shows_the_form(self):
        for query in ("?code=", "?code=%20%20", "?code=----",
                      "?code=%E2%80%8B"):          # U+200B, zero width
            resp = self._get("/certificate" + query)
            self.assertEqual(resp.status_code, 200, query)
            self.assertIn("Verify a certificate", resp.text, query)

    # -- submitting a number ---------------------------------------------

    def test_number_redirects_to_its_page(self):
        resp = self._get("/certificate?code=%s" % self.dashed.lower())
        self.assertEqual(resp.status_code, 303)
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        self.assertEqual(self._location(resp), "/certificate/%s" % self.code)
        # the French form keeps the French route
        resp = self._get("/certificat?code=%s" % self.dashed)
        self.assertEqual(self._location(resp), "/certificat/%s" % self.code)
        # and the page it leads to confirms the certificate
        resp = self.url_open("/certificate?code=%s" % self.dashed)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Laurette Saisie", resp.text)
        self.assertIn("authentic", resp.text)
        # with the way back to the form
        self.assertIn('href="/certificate"', resp.text)

    def test_wrong_number_answers_like_the_verification_page(self):
        wrong = ("2" * 12) if self.code != "2" * 12 else ("3" * 12)
        resp = self.url_open("/certificate?code=%s" % wrong)
        self.assertEqual(resp.status_code, 404)
        self.assertNotIn("Laurette", resp.text)
        # the form follows, to try again
        self.assertIn('name="code"', resp.text)

    def test_malformed_numbers_never_redirect(self):
        direct = self.url_open("/certificate/nope")
        for raw in ("nope", "AAAAAAAAAAAA",          # letters outside the alphabet
                    "%C3%A9" * 12,                   # twelve non-ASCII letters
                    "..%2F..%2Fweb%2Flogin",         # a path
                    "%2F%2Fevil.example%2Fx"):        # an external address
            resp = self._get("/certificate?code=%s" % raw)
            self.assertEqual(resp.status_code, 404, raw)
            self.assertNotIn("Location", resp.headers, raw)
            self.assertEqual(resp.headers.get("Cache-Control"), "no-store", raw)
            # exactly the verification page's answer to a malformed number
            self.assertEqual(resp.text, direct.text, raw)

    def test_typed_text_is_not_echoed(self):
        resp = self._get("/certificate?code=%3Cb%3Eqx7zv%3C%2Fb%3E")
        self.assertEqual(resp.status_code, 404)
        self.assertNotIn("qx7zv", resp.text)

    # -- /certifications --------------------------------------------------

    def test_alias_picks_the_browser_language(self):
        resp = self._get("/certifications", headers={"Accept-Language": "fr-CA,fr;q=0.9"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self._location(resp), "/certificat")
        resp = self._get("/certifications", headers={"Accept-Language": "en-US,en;q=0.9"})
        self.assertEqual(self._location(resp), "/certificate")
        # English first, French second: English
        resp = self._get("/certifications", headers={"Accept-Language": "en-GB,fr;q=0.5"})
        self.assertEqual(self._location(resp), "/certificate")

    def test_alias_keeps_a_valid_number_only(self):
        headers = {"Accept-Language": "fr-CA"}
        resp = self._get("/certifications?code=%s" % self.dashed, headers=headers)
        self.assertEqual(self._location(resp), "/certificat/%s" % self.code)
        # the redirect carries a number: no cache may keep it
        self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
        for raw in ("%2F%2Fevil.example", "..%2F..%2Fweb", "nope",
                    "AAAAAAAAAAAA", "%C3%A9" * 12):
            resp = self._get("/certifications?code=%s" % raw, headers=headers)
            self.assertEqual(resp.status_code, 302, raw)
            self.assertEqual(self._location(resp), "/certificat", raw)

    def test_alias_without_preference(self):
        """No usable browser preference - none at all, or only a language
        the browser refuses (q=0): the default language decides, never the
        first installed one by name (e.g. "English (CA)")."""
        if not self.fr:
            self.skipTest("fr_CA cannot be activated")
        for code, expected, refused in (("en_US", "/certificate", "fr;q=0"),
                                        ("fr_CA", "/certificat", "en;q=0")):
            self._set_default_lang(code)
            for header in ("", refused):
                resp = self._get("/certifications", headers={"Accept-Language": header})
                self.assertEqual(resp.status_code, 302, (code, header))
                self.assertEqual(self._location(resp), expected, (code, header))
