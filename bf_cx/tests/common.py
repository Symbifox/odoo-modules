"""Shared fixtures for the CX bridge tests.

Every opt-in bridge answers the same question: while its switch is off,
nothing whatsoever reaches the client. That invariant is the expensive
one to break - a regression there mails real clients - so it gets a
uniform harness here and each bridge test stays about its own hook.

The helpers deliberately count what LEFT (rating requests, survey
answers, queued mails) rather than what the bridge recorded internally:
a bridge that sets its own flag but still queues a mail would pass a
flag-based assertion and fail these.
"""
from unittest.mock import patch

from odoo.tests import TransactionCase

MISE_EN_PAGE = "bf_onboarding_base.bf_mail_layout"
# Ce qui ne peut venir que de l'ancienne coquille d'un courriel CX.
TRACES_COQUILLE = ("/brand/logo/", 'width="600"')


def amorcer_francais(env, modules=("bf_cx",), usagers=()):
    """Make a test that reads French independent of the database.

    The source is English: a test that expects French must say so, or it
    passes on a French database (OdooBot in fr_CA) and fails on an
    English-only one. French activated, the modules' catalogue loaded, and
    French set on the company and on the users whose language the code reads
    (get_lang reads the user's, then the company's).
    """
    env["res.lang"]._activate_lang("fr_CA")
    installes = env["ir.module.module"].search(
        [("name", "in", list(modules)), ("state", "=", "installed")]
    ).mapped("name")
    env["ir.module.module"]._load_module_terms(installes, ["fr_CA"], overwrite=True)
    env.company.partner_id.lang = "fr_CA"
    for usager in usagers:
        if usager:
            usager.lang = "fr_CA"


class CxBridgeCase(TransactionCase):
    """Base case for the opt-in bridges of the CX ecosystem."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Param = cls.env["ir.config_parameter"].sudo()
        # One guard at a time: the cooldown is neutral by default and
        # re-armed explicitly by the tests that are about it.
        cls.Param.set_param("bf_cx.solicitation_cooldown_days", "0")
        cls.cx_partner = cls.env["res.partner"].create(
            {"name": "Client Pont CX", "email": "pont-cx@example.com"}
        )

    # ------------------------------------------------------------------
    # Switches
    # ------------------------------------------------------------------
    def set_gate(self, key, enabled):
        """Set a Boolean opt-in switch the way the settings screen does.

        Settings checkboxes store the *string* 'True'/'False', never
        '1'/'0' - see param_is_true() in bf_cx.
        """
        self.Param.set_param(key, "True" if enabled else "False")

    def set_program_gate(self, key, program):
        """Set a program-valued switch (empty string means off)."""
        self.Param.set_param(key, str(program.id) if program else "")

    # ------------------------------------------------------------------
    # What actually left
    # ------------------------------------------------------------------
    def ratings_of(self, record):
        """Rating requests attached to a record (the 3-emoji rail)."""
        return self.env["rating.rating"].search(
            [("res_model", "=", record._name), ("res_id", "in", record.ids)]
        )

    def answers_of(self, program):
        """Survey answers created for a program (the invitation rail)."""
        if not program.survey_id:
            return self.env["survey.user_input"].browse()
        return self.env["survey.user_input"].search(
            [("survey_id", "=", program.survey_id.id)]
        )

    def mails_to(self, partner):
        """Mails queued or sent towards a contact, any rail."""
        return self.env["mail.mail"].search(
            [("recipient_ids", "in", partner.ids)]
        )

    # ------------------------------------------------------------------
    # Assertions
    # ------------------------------------------------------------------
    def assertNothingSent(self, record, partner=None, msg=None):
        """Assert no outbound ask was produced for a record/contact."""
        partner = partner or self.cx_partner
        self.assertFalse(
            self.ratings_of(record),
            msg or "no rating request may be created while the gate is off",
        )
        self.assertFalse(
            self.mails_to(partner),
            msg or "no mail may be queued while the gate is off",
        )
        self.assertFalse(
            partner.bf_cx_last_solicited,
            "an ask that never left must not stamp the solicitation date",
        )

    def assertHookIsolated(self, record, gate_method, host_call):
        """Assert the host flow survives a failing CX hook.

        Each bridge wraps its hook in try/except precisely so a CX
        hiccup can never block sending a report, losing a deal or
        marking a maintenance done. This drives that path by making the
        hook raise, then asserts the host call still returns.
        """
        from unittest.mock import patch

        boom = patch.object(
            type(record),
            gate_method,
            side_effect=RuntimeError("boom"),
            autospec=True,
        )
        with boom as mocked:
            host_call()
        self.assertTrue(
            mocked.called, "the host hook must call the CX gate"
        )


class CourrielMiseEnPage:
    """Mixin : un courriel CX passe par la mise en page commune, une fois.

    Le corps d'un gabarit ne porte plus de coquille ; la mise en
    page commune l'habille. Les contrôles portent sur ce qui PART (le
    `mail.mail` produit par le vrai chemin d'envoi, `send` neutralisé), et le
    nombre de traces de coquille dans l'envoi se compare à celui d'un témoin :
    le même gabarit, au corps réduit à une ligne le temps d'un envoi par le
    même chemin. Ce que la mise en page dessine elle-même (son logo, sa carte)
    s'annule ; une coquille revenue dans le corps ajoute les siennes.
    """

    def envoi_neutralise(self):
        return patch.object(
            type(self.env["mail.mail"]), "send", lambda self, *a, **k: True)

    def html_temoin(self, template, envoyer):
        """Le `body_html` d'un envoi par `envoyer()` (qui rend le mail.mail),
        le corps du gabarit réduit à une ligne dans toutes ses langues. Le corps
        stocké est remis à l'octet près, et le courriel témoin supprimé."""
        import json
        cr = self.env.cr
        self.env.flush_all()
        cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        brut = cr.fetchone()[0] or {}
        cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                   [json.dumps({k: "<p>Témoin</p>" for k in brut}), template.id])
        self.env.invalidate_all()
        try:
            mail = envoyer()
            self.assertTrue(mail, "aucun témoin produit : rien n'est mesuré")
            html = mail.body_html
            self.assertIn("Témoin", html, "le témoin n'a pas été rendu")
            mail.unlink()
        finally:
            self.env.flush_all()
            cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                       [json.dumps(brut), template.id])
            self.env.invalidate_all()
        return html

    def corps_rendu(self, template, res_id, lang):
        """Le corps du gabarit rendu seul, avant la mise en page."""
        return template._render_field(
            "body_html", [res_id], set_lang=lang)[res_id]

    def assertCorpsSansCoquille(self, template, res_id, lang):
        corps = self.corps_rendu(template, res_id, lang)
        self.assertTrue(corps and corps.strip(), "corps vide : rien n'est mesuré")
        for trace in TRACES_COQUILLE:
            self.assertNotIn(trace, corps, "coquille dans le corps de %s (%s)" % (
                template.name, lang))
        return corps

    def assertHabilleUneFois(self, mail, temoin_html):
        """`mail` : l'envoi réel ; `temoin_html` : celui de `html_temoin`."""
        self.assertTrue(mail, "aucun courriel produit : rien n'est mesuré")
        self.assertEqual(mail.body_html.count("<body"), 1,
                         "la mise en page doit habiller le courriel une seule fois")
        self.assertEqual(temoin_html.count("<body"), 1)
        for trace in TRACES_COQUILLE:
            self.assertEqual(
                mail.body_html.count(trace), temoin_html.count(trace),
                "%s en trop : une coquille habille le corps sous la mise en page" % trace)

    def assertSansEnteteDEnregistrement(self, mail, record, nom_en_tete=True):
        """Demande d'évaluation : ni bouton d'accès à l'enregistrement, ni son
        nom en en-tête. Le bouton se reconnaît à son lien
        (`/mail/view?…`, qui porte aussi un jeton d'inscription) et à son
        balisage schema.org ; `nom_en_tete=False` quand le contenu du
        courriel cite lui-même le nom de l'enregistrement."""
        corps = mail.body_html
        self.assertNotIn("Resource Booking", corps)
        self.assertNotIn("/mail/view?", corps, "bouton d'accès à l'enregistrement")
        self.assertNotIn("schema.org/ViewAction", corps)
        if nom_en_tete:
            self.assertNotIn(record.display_name, corps.replace("&#39;", "'"),
                             "le nom de l'enregistrement est en en-tête")

    def verifier_courriel(self, template, envoyer, partner, fr, en,
                          desabonnement=True):
        """Le contrôle complet d'un gabarit CX, par son vrai chemin d'envoi.

        `envoyer()` déclenche l'envoi réel et rend (mail.mail, res_id) ; il
        est appelé deux fois (témoin, puis envoi), il doit donc pouvoir
        reposer la même demande. `fr` / `en` : un texte propre au gabarit,
        dans chaque langue ; le contact est en fr_CA.
        """
        self.assertEqual(template.email_layout_xmlid, MISE_EN_PAGE)
        with self.envoi_neutralise():
            temoin = self.html_temoin(template, lambda: envoyer()[0])
            mail, res_id = envoyer()
        self.assertCorpsSansCoquille(template, res_id, "fr_CA")
        self.assertCorpsSansCoquille(template, res_id, "en_US")
        self.assertHabilleUneFois(mail, temoin)
        # Une demande d'évaluation est une NOTE envoyée au client : l'aperçu
        # (la ligne sous le sujet dans la boîte) ne doit pas la dire interne.
        for interne in ("Internal communication", "Communication interne"):
            self.assertNotIn(interne, mail.body_html)
        # Les mots, espaces confondus : la base garde ses propres retours à la ligne.
        mots = " ".join(mail.body_html.replace("&nbsp;", " ").replace("\xa0", " ").split())
        self.assertIn(fr, mots, "le courriel ne sort pas en français")
        self.assertNotIn(en, mots, "le courriel sort en anglais")
        if desabonnement:
            url = partner.bf_cx_unsubscribe_url
            self.assertTrue(url, "pas d'adresse de désabonnement : rien n'est mesuré")
            self.assertIn(url.replace("&", "&amp;"), mail.body_html)
            self.assertIn("Me désabonner", mail.body_html)
        else:
            self.assertNotIn("Me désabonner", mail.body_html)
        return mail

    def comme_a_l_installation(self, module, fichier, xmlid):
        """Le gabarit tel qu'une installation neuve le poserait : la source
        du fichier de données (corps, mise en page) en en_US seulement, puis
        le catalogue fr_CA. Une coquille revenue dans le fichier ou dans le
        catalogue se voit alors à l'envoi."""
        from lxml import etree
        from odoo.modules.module import get_module_resource
        from odoo.addons.bf_cx.i18n_content import _read_template_sources
        corps = _read_template_sources(module, fichier)[xmlid][2]
        arbre = etree.parse(get_module_resource(module, "data", fichier))
        record = arbre.find(".//record[@id='%s']" % xmlid)
        layout = record.findtext("field[@name='email_layout_xmlid']") or None
        template = self.env.ref("%s.%s" % (module, xmlid))
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = jsonb_build_object('en_US', %s),"
            " email_layout_xmlid = %s WHERE id = %s", (corps, layout, template.id))
        self.env.invalidate_all()
        self.env["ir.module.module"]._load_module_terms([module], ["fr_CA"])
        return template
