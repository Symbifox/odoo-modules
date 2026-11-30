"""Les quatre courriels de bf_cx passent par la mise en page commune.

Chaque courriel est envoyé par son VRAI chemin (vague, rappel, accusé de
plainte, vague 360), `mail.mail.send` neutralisé, à un contact en fr_CA. Deux
sources sont éprouvées :

* ce que la base porte (après la migration 18.0.1.14.0) ;
* ce qu'une installation neuve porterait : la source du fichier de données et
  le français que `apply_cx_i18n` en tire (le crochet d'installation). Une
  coquille revenue dans le fichier fait échouer l'essai.

Et la migration elle-même, sur des corps stockés à la coquille (relevés dans une
base réelle avant la 18.0.1.14.0, `data/coquille_cx_invite.json`) : elle
découpe, rejoue sans rien toucher, garde une langue sans coquille, et refuse en
bloc un corps qu'elle ne sait pas lire.
"""
import json
import re
import logging
from pathlib import Path

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_cx.coquille import (
    MISE_EN_PAGE, convertir_gabarits, porte_la_coquille)
from odoo.addons.bf_cx.i18n_content import (
    _read_template_sources, _text_only, apply_cx_i18n)

from .common import CourrielMiseEnPage, amorcer_francais

DONNEES = Path(__file__).parent / "data"
_logger = logging.getLogger(__name__)

# xmlid -> (fichier de données, un texte français propre au gabarit, le même
#           en anglais, lien de désabonnement attendu)
GABARITS = {
    "mail_template_cx_invite": (
        "mail_template_data.xml", "Répondre au sondage", "Take the survey", True),
    "mail_template_cx_reminder": (
        "mail_template_data.xml", "Petit rappel", "A quick reminder", True),
    "mail_template_complaint_ack": (
        "mail_template_data.xml", "Votre code de confirmation",
        "Your confirmation code", True),
    # Interne : volontairement sans lien de désabonnement (voir le fichier).
    "mail_template_cx_360_invite": (
        "survey_360_data.xml", "Donner ma rétroaction", "Give my feedback", False),
}


@tagged("post_install", "-at_install")
class TestCxMiseEnPage(CourrielMiseEnPage, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        amorcer_francais(cls.env, usagers=(cls.env.user,))
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_cx.solicitation_cooldown_days", "0")
        cls.client = cls.env["res.partner"].create({
            "name": "Client Mise en page", "email": "mise-en-page-cx@example.com",
            "lang": "fr_CA"})
        cls.collegue = cls.env["res.partner"].create({
            "name": "Collègue Mise en page", "email": "collegue-cx@example.com",
            "lang": "fr_CA"})
        cls.program = cls.env["bf.cx.program"].create({
            "name": "Programme mise en page",
            "program_type": "nps",
            "survey_id": cls.env.ref("bf_cx.survey_nps_default").id,
            "invite_template_id": cls.env.ref("bf_cx.mail_template_cx_invite").id,
            "reminder_template_id": cls.env.ref("bf_cx.mail_template_cx_reminder").id,
        })
        cls.program_360 = cls.env.ref("bf_cx.program_360_default")
        cls.program_360.invite_template_id = cls.env.ref(
            "bf_cx.mail_template_cx_360_invite")

    # ── Les vrais chemins d'envoi ───────────────────────────────────────

    def _dernier_mail(self, partner):
        return self.env["mail.mail"].search(
            [("recipient_ids", "in", partner.ids)], order="id desc", limit=1)

    def _envoyer(self, xmlid):
        """Envoie par le chemin réel de `xmlid` ; rend (mail.mail, res_id)."""
        if xmlid == "mail_template_cx_360_invite":
            wave = self.env["bf.cx.wave"].create({
                "program_id": self.program_360.id,
                "partner_ids": [(6, 0, self.collegue.ids)]})
            wave.action_send()
            return self._dernier_mail(self.collegue), wave.user_input_ids[:1].id
        if xmlid == "mail_template_complaint_ack":
            complaint = self.env["bf.cx.complaint"].create({
                "name": "Plainte mise en page", "description": "Délai",
                "partner_id": self.client.id})
            complaint.action_acknowledge()
            return self._dernier_mail(self.client), complaint.id
        wave = self.env["bf.cx.wave"].create({
            "program_id": self.program.id,
            "partner_ids": [(6, 0, self.client.ids)]})
        wave.action_send()
        if xmlid == "mail_template_cx_reminder":
            self._dernier_mail(self.client).unlink()
            wave.action_remind()
        return self._dernier_mail(self.client), wave.user_input_ids[:1].id

    def _verifier(self, xmlid):
        _fichier, fr, en, desabonnement = GABARITS[xmlid]
        return self.verifier_courriel(
            self.env.ref("bf_cx.%s" % xmlid), lambda: self._envoyer(xmlid),
            self.collegue if "360" in xmlid else self.client, fr, en, desabonnement)

    def _comme_a_l_installation(self, crochet=True):
        """La base remise comme une installation neuve la laisserait : la
        source du fichier de données en en_US seulement, puis le crochet
        d'installation (qui écrit le français, tiré du fichier) et le
        catalogue. Sans le crochet, le français vient du seul catalogue
        (une langue installée après le module)."""
        sources = {}
        for fichier in ("mail_template_data.xml", "survey_360_data.xml"):
            sources.update(_read_template_sources("bf_cx", fichier))
        for xmlid in GABARITS:
            template = self.env.ref("bf_cx.%s" % xmlid)
            self.env.cr.execute(
                "UPDATE mail_template SET body_html = jsonb_build_object('en_US', %s),"
                " email_layout_xmlid = NULL WHERE id = %s",
                (sources[xmlid][2], template.id))
        self.env.invalidate_all()
        if crochet:
            apply_cx_i18n(self.env)
        self.env["ir.module.module"]._load_module_terms(["bf_cx"], ["fr_CA"])
        # email_layout_xmlid n'est pas traduisible : le fichier le porte, on le
        # relit du fichier plutôt que de le supposer.
        from lxml import etree
        from odoo.modules.module import get_module_resource
        for fichier in ("mail_template_data.xml", "survey_360_data.xml"):
            arbre = etree.parse(get_module_resource("bf_cx", "data", fichier))
            for record in arbre.findall(".//record[@model='mail.template']"):
                self.env.ref("bf_cx.%s" % record.get("id")).email_layout_xmlid = (
                    record.findtext("field[@name='email_layout_xmlid']") or False)

    # ── Ce que la base porte ────────────────────────────────────────────

    def test_invitation(self):
        self._verifier("mail_template_cx_invite")

    def test_rappel(self):
        self._verifier("mail_template_cx_reminder")

    def test_accuse_de_plainte(self):
        mail = self._verifier("mail_template_complaint_ack")
        complaint = self.env["bf.cx.complaint"].search(
            [("partner_id", "=", self.client.id)], order="id desc", limit=1)
        self.assertIn(complaint.confirmation_code, mail.body_html)

    def test_invitation_360(self):
        self._verifier("mail_template_cx_360_invite")

    # ── Ce qu'une installation neuve porterait ──────────────────────────

    def test_installation_neuve(self):
        self._comme_a_l_installation()
        for xmlid in GABARITS:
            with self.subTest(xmlid=xmlid):
                self._verifier(xmlid)

    def test_installation_neuve_par_le_seul_catalogue(self):
        self._comme_a_l_installation(crochet=False)
        for xmlid in GABARITS:
            with self.subTest(xmlid=xmlid):
                self._verifier(xmlid)

    def test_le_bouton_ne_prend_pas_l_accent_brut(self):
        """Texte blanc sur l'accent brut : 2,6:1 pour l'accent par défaut. Le bouton prend
        l'accent assombri (bluefox_branding), à défaut brand_dark."""
        company = self.env.company
        company.report_brand_primary = "#29ABE2"
        with self.envoi_neutralise():
            mail, _res = self._envoyer("mail_template_cx_invite")
        # Le bouton seul : la mise en page peint son filet d'accent en brand_primary brut,
        # légitimement (aucun texte dessus).
        bouton = re.search(r"<a[^>]*/survey/start/[^>]*>", mail.body_html.replace(" ", ""))
        self.assertTrue(bouton, "bouton du sondage introuvable : rien n'est mesuré")
        self.assertNotIn("background-color:#29ABE2", bouton.group(0))
        if hasattr(company, "_brand_primary_on_white"):
            attendu = company._brand_primary_on_white()
            self.assertNotEqual(attendu.lower(), "#29abe2")
        else:
            attendu = company.report_brand_dark or "#2E3132"
        self.assertIn("background-color:%s" % attendu, bouton.group(0))

    # ── La migration ────────────────────────────────────────────────────

    def _poser(self, template, valeurs, layout=None):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = %s"
            " WHERE id = %s", [json.dumps(valeurs), layout, template.id])
        self.env.invalidate_all()

    def _brut(self, template):
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s",
            [template.id])
        return self.env.cr.fetchone()

    def test_migration_decoupe_et_rejoue(self):
        anciens = json.loads((DONNEES / "coquille_cx_invite.json").read_text())
        self.assertTrue(all(porte_la_coquille(v) for v in anciens.values()),
                        "la pièce n'a pas de coquille : rien n'est mesuré")
        template = self.env.ref("bf_cx.mail_template_cx_invite")
        self._poser(template, anciens)
        bilan = convertir_gabarits(
            self.env.cr, "bf_cx", ["mail_template_cx_invite"], _logger)
        self.assertEqual(bilan, {"mail_template_cx_invite": "converti"})
        valeurs, layout = self._brut(template)
        self.assertEqual(layout, MISE_EN_PAGE)
        self.assertEqual(set(valeurs), set(anciens))
        source = _read_template_sources("bf_cx", "mail_template_data.xml")[
            "mail_template_cx_invite"][2]
        for lang, corps in valeurs.items():
            self.assertFalse(porte_la_coquille(corps), lang)
        # Les mots sont ceux de la source, et du français pour le français.
        self.assertEqual(_text_only(valeurs["en_US"]), _text_only(source))
        self.assertIn("Répondre au sondage", valeurs["fr_CA"])
        self.assertIn("button_color", valeurs["fr_CA"])
        # Rejouée : rien ne bouge.
        bilan = convertir_gabarits(
            self.env.cr, "bf_cx", ["mail_template_cx_invite"], _logger)
        self.assertEqual(bilan, {"mail_template_cx_invite": "sans coquille"})
        self.assertEqual(self._brut(template), (valeurs, layout))
        # Et l'envoi réel sort habillé une fois, en français.
        self._verifier("mail_template_cx_invite")

    def test_migration_garde_une_langue_deja_decoupee(self):
        anciens = json.loads((DONNEES / "coquille_cx_invite.json").read_text())
        template = self.env.ref("bf_cx.mail_template_cx_invite")
        maison = "<p>Bonjour, un mot de chez nous.</p>"
        self._poser(template, {"en_US": anciens["en_US"], "fr_CA": maison})
        bilan = convertir_gabarits(
            self.env.cr, "bf_cx", ["mail_template_cx_invite"], _logger)
        self.assertEqual(bilan, {"mail_template_cx_invite": "converti"})
        valeurs, layout = self._brut(template)
        self.assertEqual(valeurs["fr_CA"], maison)
        self.assertFalse(porte_la_coquille(valeurs["en_US"]))
        self.assertEqual(layout, MISE_EN_PAGE)

    def test_migration_refuse_en_bloc(self):
        """Une langue à coquille illisible : le gabarit entier reste tel quel,
        sans mise en page commune (sinon cette langue partirait habillée
        deux fois)."""
        anciens = json.loads((DONNEES / "coquille_cx_invite.json").read_text())
        template = self.env.ref("bf_cx.mail_template_cx_invite")
        # Le titre de l'en-tête retiré : un repère manque.
        abime = anciens["fr_CA"].replace("font-size:22px", "font-size:21px")
        self.assertNotEqual(abime, anciens["fr_CA"])
        valeurs = {"en_US": anciens["en_US"], "fr_CA": abime}
        self._poser(template, valeurs)
        bilan = convertir_gabarits(
            self.env.cr, "bf_cx", ["mail_template_cx_invite"], _logger)
        self.assertEqual(bilan, {"mail_template_cx_invite": "refuse"})
        self.assertEqual(self._brut(template), (valeurs, None))

    def test_un_gabarit_refait_a_la_main_garde_sa_mise_en_page(self):
        template = self.env.ref("bf_cx.mail_template_cx_reminder")
        maison = {"en_US": "<p>Hand made</p>", "fr_CA": "<p>Fait main</p>"}
        self._poser(template, maison, "mail.mail_notification_light")
        bilan = convertir_gabarits(
            self.env.cr, "bf_cx", ["mail_template_cx_reminder"], _logger)
        self.assertEqual(bilan, {"mail_template_cx_reminder": "sans coquille"})
        self.assertEqual(self._brut(template), (maison, "mail.mail_notification_light"))


@tagged("post_install", "-at_install")
class TestCxCleDEvaluationBornee(TransactionCase):
    """La mise en page du gabarit ne s'applique qu'à la demande d'évaluation
    elle-même.

    `rating_send_request` pose une clé (`bf_cx_rating_template`, l'id du
    gabarit) ; `message_post_with_source` la consomme, ne remplace la mise en
    page légère que pour CE gabarit, et ne laisse passer qu'une marque qui
    nomme le modèle, les enregistrements et la mise en page
    (`bf_cx_rating_post`). L'en-tête et le sous-type ne sont retirés qu'au
    message que cette marque désigne.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        cls.client = Partner.create({"name": "Client Clé", "email": "cle-cx@example.com"})
        cls.autre = Partner.create({"name": "Autre Clé", "email": "autre-cx@example.com"})
        model = cls.env["ir.model"]._get_id("res.partner")
        valeurs = {
            "model_id": model, "subject": "Clé", "body_html": "<p>Clé</p>",
            "partner_to": "{{ object.id }}", "email_layout_xmlid": MISE_EN_PAGE,
        }
        cls.gabarit = cls.env["mail.template"].create(dict(valeurs, name="Gabarit A"))
        cls.autre_gabarit = cls.env["mail.template"].create(dict(valeurs, name="Gabarit B"))

    def _poster(self, cle):
        from unittest.mock import patch
        vus = []
        Thread = type(self.client)
        origine = Thread._notify_by_email_render_layout

        def espion(thread, message, recipients_group, msg_vals=False, render_values=None):
            vus.append(dict(thread.env.context))
            return origine(thread, message, recipients_group, msg_vals=msg_vals,
                           render_values=render_values)
        with patch.object(type(self.env["mail.mail"]), "send", lambda s, *a, **k: True), \
                patch.object(Thread, "_notify_by_email_render_layout", espion):
            message = self.client.with_context(bf_cx_rating_template=cle).message_post_with_source(
                self.gabarit, email_layout_xmlid="mail.mail_notification_light",
                subtype_xmlid="mail.mt_note")
        self.assertTrue(vus, "aucun courriel rendu : rien n'est mesuré")
        return message, vus

    def test_la_cle_ne_vaut_que_pour_son_gabarit(self):
        message, vus = self._poster(self.autre_gabarit.id)
        self.assertEqual(message.email_layout_xmlid, "mail.mail_notification_light")
        self.assertFalse(any(c.get("bf_cx_rating_post") for c in vus))
        message, vus = self._poster(self.gabarit.id)
        self.assertEqual(message.email_layout_xmlid, MISE_EN_PAGE)

    def test_la_cle_ne_va_pas_plus_loin_que_le_message(self):
        _message, vus = self._poster(self.gabarit.id)
        for contexte in vus:
            self.assertFalse(contexte.get("bf_cx_rating_template"),
                             "la clé de rating_send_request a débordé dans l'envoi")
            self.assertEqual(contexte.get("bf_cx_rating_post"),
                             ("res.partner", (self.client.id,), MISE_EN_PAGE))

    def test_la_marque_ne_designe_que_la_demande(self):
        Message = self.env["mail.message"]

        def message(record, layout):
            return Message.create({"model": record._name, "res_id": record.id,
                                   "body": "<p>x</p>", "email_layout_xmlid": layout,
                                   "message_type": "notification"})
        marque = ("res.partner", (self.client.id,), MISE_EN_PAGE)
        marque_env = self.client.with_context(bf_cx_rating_post=marque)
        self.assertTrue(marque_env._bf_cx_est_demande_d_evaluation(
            message(self.client, MISE_EN_PAGE)))
        # Un autre dossier, une autre mise en page, ou pas de marque : non.
        self.assertFalse(marque_env._bf_cx_est_demande_d_evaluation(
            message(self.autre, MISE_EN_PAGE)))
        self.assertFalse(marque_env._bf_cx_est_demande_d_evaluation(
            message(self.client, "mail.mail_notification_light")))
        self.assertFalse(self.client._bf_cx_est_demande_d_evaluation(
            message(self.client, MISE_EN_PAGE)))
