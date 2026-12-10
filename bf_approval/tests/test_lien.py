"""L'invité externe répond par son lien personnel."""
import base64
import hashlib
import re
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.bf_approval.controllers import main as controleur

CHOIX = "odoo.addons.bf_approval.models.approval_line.secrets.choice"


class _Commun:
    def _retenir_les_envois(self):
        """Un envoi immédiat (`force_send`, le code) part puis s'efface
        (`auto_delete`) : on le retient en file pour lire ce qu'il dit."""
        self.patch(type(self.env["mail.mail"]), "send",
                   lambda courriels, *a, **kw: True)

    @classmethod
    def _preparer(cls):
        # Une base peut n'avoir que en_CA et fr_CA d'actifs : une langue inactive retombe sur
        # celle du demandeur. On active en_US dans la transaction de l'essai
        # plutôt que de supposer l'état de la base.
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.env["bf.approval.target"].search([]).unlink()
        cls.demandeur = new_test_user(
            cls.env, "lien_demandeur", name="Dora Demandeuse",
            groups="base.group_user", email="dora@example.com", lang="en_US")
        cls.anne = new_test_user(
            cls.env, "lien_anne", name="Anne Collegue",
            groups="base.group_user", email="anne@example.com")
        cls.invitee = cls.env["res.partner"].create({
            "name": "Ines Invitee", "email": "ines@example.org",
            "lang": "en_US"})
        cls.autre = cls.env["res.partner"].create({
            "name": "Omar Autre", "email": "omar@example.org",
            "lang": "en_US"})
        cls.fiche = cls.env["res.partner"].create({"name": "Proces-verbal"})

    def _demande(self, lignes=None, envoyer=True, **vals):
        demande = self.env["bf.approval.request"].with_user(
            self.demandeur).create(dict({
                "name": "Approuver le PV de decembre",
                "res_model": "res.partner",
                "res_id": self.fiche.id,
            }, **vals))
        for partenaire, requis in (lignes or [(self.invitee, True)]):
            self.env["bf.approval.line"].with_user(self.demandeur).create({
                "request_id": demande.id, "partner_id": partenaire.id,
                "required": requis})
        if envoyer:
            demande.action_send()
        return demande

    @staticmethod
    def _ligne_de(demande, partenaire):
        return demande.line_ids.filtered(lambda l: l.partner_id == partenaire)

    def _courriels(self, partenaire, contient="", adresse=None):
        """Les courriels partis à l'adresse (par défaut, celle du contact)."""
        return self.env["mail.mail"].sudo().search([
            ("email_to", "ilike", adresse or partenaire.email),
            ("body_html", "ilike", contient)])


@tagged("post_install", "-at_install")
class TestLienModele(_Commun, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer()

    @contextmanager
    def refuse(self, classe, motif=None):
        """Exige CETTE classe d'exception (`AccessError` hérite de
        `UserError`)."""
        with self.assertRaises(UserError) as prise:
            yield
        self.assertIs(type(prise.exception), classe, str(prise.exception))
        if motif:
            self.assertIn(motif, str(prise.exception))

    # ------------------------------------------------------- l'invitation
    def test_invitation_part_detachee_et_le_jeton_ne_se_lit_nulle_part(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True),
                                        (self.invitee, True)])
        ligne = self._ligne_de(demande, self.invitee)
        jeton = ligne.sudo().access_token
        courriels = self._courriels(self.invitee, jeton)
        self.assertEqual(len(courriels), 1)
        self.assertIn(ligne._url_lien(), courriels.body_html)
        self.assertFalse(courriels.model)
        self.assertFalse(courriels.res_id)
        self.assertEqual(courriels.author_id,
                         demande.company_id.partner_id)
        # Une mise en page enveloppe le corps (celle de bluefox_branding
        # s'il est installé, la copie de secours de bf_onboarding_base sinon).
        self.assertIn("<body", courriels.body_html)
        self.assertIn("Open and answer", courriels.body_html)
        # Le fond du bouton et la couleur de son texte dans le même style :
        # un habillage de courriel repeint sinon le fond bleu en encre,
        # sous un texte foncé. Lu sur le corps AVANT la mise en page : dans le
        # courriel en file, l'habillage a déjà repeint ce qu'il fallait repeindre,
        # et l'essai n'y verrait plus la cellule fautive.
        primaire = ligne._marque()["primary"]
        corps = self.env.ref("bf_approval.mail_template_approval_invite") \
            ._render_field("body_html", ligne.ids)[ligne.id]
        styles = re.findall(r'style="([^"]*background-color:\s*%s[^"]*)"'
                            % re.escape(primaire), str(corps), re.I)
        self.assertEqual(len(styles), 2, "la cellule et le lien du bouton")
        for style in styles:
            self.assertRegex(style, r"(?<![-\w])color:")
        # Ni la collègue approbatrice, ni le demandeur ne lisent le jeton :
        # ni par recherche, ni par LECTURE directe du message (Odoo laisse
        # lire un message à son create_uid ; la recherche ne le disait pas).
        message = courriels.mail_message_id
        self.assertEqual(message.create_uid.id, 1)
        for qui in (self.anne, self.demandeur):
            self.assertFalse(self.env["mail.message"].with_user(qui).search(
                [("body", "ilike", jeton)]), qui.name)
            with self.refuse(AccessError):
                message.with_user(qui).read(["body"])
        # La collègue n'a pas de lien : elle a son activité.
        self.assertFalse(self._courriels(self.anne.partner_id,
                                         "/approbation/"))

    def test_externe_sans_courriel_refuse_a_l_envoi(self):
        sans = self.env["res.partner"].create({"name": "Sans Adresse"})
        demande = self._demande(lignes=[(sans, True)], envoyer=False)
        with self.refuse(UserError, "no valid email"):
            demande.action_send()
        self.assertEqual(demande.state, "draft")

    def test_ajout_d_un_externe_sans_courriel_apres_l_envoi_refuse(self):
        demande = self._demande()
        sans = self.env["res.partner"].create({"name": "Sans Adresse",
                                               "email": "pas une adresse"})
        with self.refuse(UserError, "no valid email"):
            self.env["bf.approval.line"].with_user(self.demandeur).create({
                "request_id": demande.id, "partner_id": sans.id})

    def test_changer_la_personne_change_le_jeton_et_renvoie_un_lien(self):
        demande = self._demande()
        ligne = demande.line_ids
        ancien = ligne.sudo().access_token
        ligne.with_user(self.demandeur).write({"partner_id": self.autre.id})
        nouveau = ligne.sudo().access_token
        self.assertNotEqual(ancien, nouveau)
        self.assertTrue(self._courriels(self.autre, nouveau))

    def test_la_trace_du_lien_ne_s_ecrit_pas_directement(self):
        demande = self._demande()
        ligne = demande.line_ids.with_user(self.demandeur)
        for vals in ({"answered_through": "link"},
                     {"link_opened_on": fields.Datetime.now()},
                     {"reminder_count": 5},
                     {"code_verified_on": fields.Datetime.now()}):
            with self.refuse(AccessError):
                ligne.write(vals)
        Ligne = self.env["bf.approval.line"].with_user(self.demandeur)
        brouillon = self._demande(envoyer=False)
        with self.refuse(AccessError):
            Ligne.create({"request_id": brouillon.id,
                          "partner_id": self.autre.id,
                          "reminder_count": 2})
        with self.refuse(AccessError):
            Ligne.with_context(default_answered_through="link").create({
                "request_id": brouillon.id, "partner_id": self.autre.id})

    def test_exiger_un_code_se_fige_a_l_envoi(self):
        demande = self._demande()
        with self.refuse(UserError, "Once sent"):
            demande.with_user(self.demandeur).write({"require_code": True})

    # ---------------------------------------------------------- relances
    def test_relances_espacees_et_plafonnees(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_approval.reminder_max", "2")
        demande = self._demande(lignes=[(self.anne.partner_id, True),
                                        (self.invitee, True)])
        ligne = self._ligne_de(demande, self.invitee).sudo()
        Ligne = self.env["bf.approval.line"]

        def relances():
            return self.env["mail.mail"].sudo().search_count([
                ("email_to", "ilike", self.invitee.email),
                ("subject", "ilike", "Reminder")])

        Ligne._cron_relancer()
        self.assertEqual(relances(), 0, "trop tôt")
        ligne.invited_on = fields.Datetime.now() - timedelta(days=4)
        # La collègue aussi est en retard : seule la garde l'épargne.
        self._ligne_de(demande, self.anne.partner_id).sudo().invited_on = (
            fields.Datetime.now() - timedelta(days=4))
        Ligne._cron_relancer()
        self.assertEqual((relances(), ligne.reminder_count), (1, 1))
        Ligne._cron_relancer()
        self.assertEqual(relances(), 1, "relance le même jour")
        ligne.last_reminder_on = fields.Datetime.now() - timedelta(days=4)
        Ligne._cron_relancer()
        self.assertEqual(relances(), 2)
        ligne.last_reminder_on = fields.Datetime.now() - timedelta(days=4)
        Ligne._cron_relancer()
        self.assertEqual(relances(), 2, "plafond dépassé")
        self.assertIn("Reminder emailed to Ines Invitee",
                      "".join(demande.message_ids.mapped("body")))
        # La collègue n'est jamais relancée par courriel (en toute langue :
        # elle est en fr_CA, sa relance dirait « Rappel »).
        self.assertFalse(self._courriels(self.anne.partner_id,
                                         "/approbation/"))
        self.assertEqual(self._ligne_de(
            demande, self.anne.partner_id).reminder_count, 0)

    def test_pas_de_relance_si_coupee_ou_deja_repondu(self):
        coupee = self._demande(send_reminders=False)
        repondu = self._demande(lignes=[(self.autre, True)])
        repondu.line_ids.sudo()._repondre("approved", par_lien=True)
        for demande in (coupee, repondu):
            demande.line_ids.sudo().invited_on = (
                fields.Datetime.now() - timedelta(days=10))
        self.env["bf.approval.line"]._cron_relancer()
        self.assertFalse((coupee | repondu).line_ids.filtered(
            "reminder_count"))

    def test_renvoyer_le_lien(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True),
                                        (self.invitee, True)])
        externe = self._ligne_de(demande, self.invitee)
        externe.with_user(self.demandeur).action_resend_link()
        self.assertEqual(externe.reminder_count, 1)
        self.assertIn("sent the personal link again",
                      "".join(demande.message_ids.mapped("body")))
        with self.refuse(AccessError):
            externe.with_user(self.anne).action_resend_link()
        with self.refuse(UserError, "answers in Odoo"):
            self._ligne_de(demande, self.anne.partner_id).with_user(
                self.demandeur).action_resend_link()
        externe.sudo()._repondre("approved", par_lien=True)
        with self.refuse(UserError, "Only an awaited answer"):
            externe.with_user(self.demandeur).action_resend_link()

    # ------------------------------------------------------------- le code
    def test_code_essais_limites_usage_unique_et_expiration(self):
        self._retenir_les_envois()
        demande = self._demande(require_code=True)
        ligne = demande.line_ids.sudo()
        with patch(CHOIX, return_value="7"):
            self.assertTrue(ligne._code_envoyer())
        self.assertTrue(self._courriels(self.invitee, "777777"))
        self.assertFalse(ligne._code_envoyer(), "délai entre deux envois")
        for _i in range(5):
            self.assertFalse(ligne._code_verifier("000000"))
        self.assertFalse(ligne._code_verifier("777777"), "essais épuisés")
        ligne.code_sent_on = fields.Datetime.now() - timedelta(seconds=40)
        with patch(CHOIX, return_value="4"):
            self.assertTrue(ligne._code_envoyer())
        self.assertTrue(ligne._code_verifier(" 444 444 "))
        self.assertTrue(ligne.code_verified_on)
        self.assertFalse(ligne._code_verifier("444444"), "usage unique")
        ligne.code_sent_on = fields.Datetime.now() - timedelta(seconds=40)
        with patch(CHOIX, return_value="5"):
            ligne._code_envoyer()
        ligne.code_sent_on = fields.Datetime.now() - timedelta(minutes=11)
        self.assertFalse(ligne._code_verifier("555555"), "expiré")

    def test_code_plafond_des_envois_puis_reouverture(self):
        self._retenir_les_envois()
        demande = self._demande(require_code=True)
        ligne = demande.line_ids.sudo()
        ligne.write({"code_send_count": 10,
                     "code_sent_on": fields.Datetime.now()})
        self.assertFalse(ligne._code_envoyer())
        # Une heure après le dernier envoi, le plafond se rouvre.
        ligne.code_sent_on = fields.Datetime.now() - timedelta(minutes=61)
        self.assertTrue(ligne._code_envoyer())
        # Et le demandeur le débloque en renvoyant le lien.
        ligne.write({"code_send_count": 10,
                     "code_sent_on": fields.Datetime.now()})
        demande.line_ids.with_user(self.demandeur).action_resend_link()
        self.assertEqual(ligne.code_send_count, 0)

    # ------------------------------------------------- l'adresse du lien
    def test_relance_et_code_vont_a_l_adresse_de_l_invitation(self):
        """Un employé qui change l'adresse du contact ne détourne ni les
        relances ni le code."""
        self._retenir_les_envois()
        demande = self._demande(require_code=True)
        ligne = demande.line_ids.sudo()
        self.assertEqual(ligne.invited_email, "ines@example.org")
        jeton = ligne.access_token
        self.invitee.email = "pirate@example.net"
        ligne.invited_on = fields.Datetime.now() - timedelta(days=4)
        self.env["bf.approval.line"]._cron_relancer()
        ligne._code_envoyer()
        self.assertFalse(self._courriels(self.invitee, adresse="pirate@"))
        # L'invitation, la relance et le code : tous à l'adresse d'origine.
        self.assertEqual(len(self._courriels(
            self.invitee, adresse="ines@example.org")), 3)
        self.assertEqual(ligne.access_token, jeton)

    def test_renvoyer_a_une_adresse_corrigee_change_le_lien(self):
        demande = self._demande()
        ligne = demande.line_ids.sudo()
        ancien = ligne.access_token
        self.invitee.email = "ines.corrigee@example.org"
        # Le demandeur seul ne renvoie pas à une adresse changée : qui
        # modifie le contact recevrait le lien.
        with self.refuse(AccessError, "Only an approvals manager"):
            demande.line_ids.with_user(self.demandeur).action_resend_link()
        self.assertEqual(ligne.access_token, ancien)
        self.demandeur.groups_id += self.env.ref(
            "bf_approval.group_bf_approval_manager")
        demande.line_ids.with_user(self.demandeur).action_resend_link()
        self.assertNotEqual(ligne.access_token, ancien)
        self.assertEqual(ligne.invited_email, "ines.corrigee@example.org")
        self.assertTrue(self._courriels(self.invitee, ligne.access_token))
        self.assertIn("the previous link no longer works",
                      "".join(demande.message_ids.mapped("body")))

    # --------------------------------------------------------- les personnes
    def test_un_collegue_archive_reste_un_collegue(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True)])
        ligne = demande.line_ids
        self.anne.active = False
        ligne.invalidate_recordset()
        self.assertEqual(ligne.user_id, self.anne)
        self.assertFalse(ligne.is_external)
        ligne.sudo().invited_on = fields.Datetime.now() - timedelta(days=10)
        self.env["bf.approval.line"]._cron_relancer()
        self.assertFalse(self._courriels(self.anne.partner_id,
                                         "/approbation/"))

    def test_le_motif_ne_passe_pas_au_remplacant(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True)])
        ligne = demande.line_ids
        ligne.with_user(self.anne).comment = "Brouillon : section 4"
        ligne.with_user(self.demandeur).partner_id = self.invitee
        self.assertFalse(ligne.comment)

    def test_courriel_sans_le_message_quand_un_code_est_exige(self):
        self._demande(require_code=True,
                      description="<p>Secret du conseil</p>")
        self.assertFalse(self._courriels(self.invitee, "Secret du conseil"))
        self.assertTrue(self._courriels(self.invitee, "Open and answer"))


@tagged("post_install", "-at_install")
class TestLienPage(_Commun, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._preparer()

    def setUp(self):
        super().setUp()
        controleur._echecs.clear()
        self.addCleanup(controleur._echecs.clear)

    def _url(self, ligne, suffixe=""):
        return (f"/approbation/{ligne.id}/{ligne.sudo().access_token}"
                f"{suffixe}")

    def _get(self, url, opener=None, **kw):
        if opener is None:
            return self.url_open(url, allow_redirects=False, **kw)
        return opener.get(self.base_url() + url, allow_redirects=False,
                          timeout=30, **kw)

    def _poster(self, ligne, suffixe, donnees, opener=None):
        page = self._get(self._url(ligne), opener=opener)
        jeton = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        self.assertTrue(jeton, page.text[:400])
        donnees = dict(donnees, csrf_token=jeton.group(1))
        url = self._url(ligne, suffixe)
        if opener is None:
            return self.url_open(url, data=donnees, allow_redirects=False)
        return opener.post(self.base_url() + url, data=donnees,
                           allow_redirects=False, timeout=30)

    # ------------------------------------------------------------ la page
    def test_page_montre_la_demande_avec_ses_en_tetes(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True),
                                        (self.invitee, True)],
                                description="<p>Relire la section 3</p>")
        ligne = self._ligne_de(demande, self.invitee)
        page = self._get(self._url(ligne))
        self.assertEqual(page.status_code, 200)
        for attendu in ("Approuver le PV de decembre", "Dora Demandeuse",
                        "Relire la section 3", "I approve",
                        "I request changes", demande.reference):
            self.assertIn(attendu, page.text)
        # Les autres approbateurs ne s'affichent pas à l'invité.
        self.assertNotIn("Anne Collegue", page.text)
        self.assertEqual(page.headers["X-Frame-Options"], "DENY")
        self.assertIn("no-store", page.headers["Cache-Control"])
        self.assertIn("noindex", page.headers["X-Robots-Tag"])
        self.assertEqual(page.headers["Referrer-Policy"], "no-referrer")
        self.assertTrue(ligne.link_opened_on)

    def test_page_et_courriel_dans_la_langue_de_l_invitee(self):
        if "fr_CA" not in dict(self.env["res.lang"].get_installed()):
            self.env["res.lang"]._activate_lang("fr_CA")
        francaise = self.env["res.partner"].create({
            "name": "Francine Externe", "email": "francine@example.org",
            "lang": "fr_CA"})
        sans_langue = self.env["res.partner"].create({
            "name": "Sam Ailleurs", "email": "sam@example.org",
            "lang": False})
        demande = self._demande(lignes=[(francaise, True),
                                        (sans_langue, True)])
        page = self._get(self._url(self._ligne_de(demande, francaise)))
        self.assertIn("J'approuve", page.text)
        self.assertIn('lang="fr"', page.text)
        self.assertTrue(self._courriels(francaise, "Ouvrir et répondre"))
        # Sans langue à son contact : celle du demandeur (en_US ici).
        page = self._get(self._url(self._ligne_de(demande, sans_langue)))
        self.assertIn("I approve", page.text)

    def test_jeton_faux_d_une_autre_ligne_ou_trafique_rend_404(self):
        demande = self._demande(lignes=[(self.invitee, True),
                                        (self.autre, True)])
        ligne = self._ligne_de(demande, self.invitee)
        autre = self._ligne_de(demande, self.autre)
        for url in (f"/approbation/{ligne.id}/faux",
                    f"/approbation/{ligne.id}/{autre.sudo().access_token}",
                    f"/approbation/{ligne.id}/%C3%A9t%C3%A9",
                    f"/approbation/99999999999/{ligne.sudo().access_token}"):
            self.assertEqual(self._get(url).status_code, 404, url)

    def test_dix_jetons_faux_bloquent_la_ligne_pour_l_adresse(self):
        demande = self._demande(lignes=[(self.invitee, True),
                                        (self.autre, True)])
        ligne = self._ligne_de(demande, self.invitee)
        autre = self._ligne_de(demande, self.autre)
        for _i in range(10):
            self._get(f"/approbation/{ligne.id}/faux")
        self.assertEqual(self._get(self._url(ligne)).status_code, 404)
        # Les autres invités derrière la même adresse ne sont pas coupés.
        self.assertEqual(self._get(self._url(autre)).status_code, 200)
        controleur._echecs.clear()
        self.assertEqual(self._get(self._url(ligne)).status_code, 200)

    def test_caractere_nul_dans_le_motif_sans_erreur_500(self):
        ligne = self._demande().line_ids
        reponse = self._poster(ligne, "/repondre", {
            "decision": "changes", "motif": "Corriger\x00 la date"})
        self.assertIn(reponse.status_code, (200, 303))
        ligne.invalidate_recordset()
        self.assertEqual(ligne.comment, "Corriger la date")

    def test_une_session_interne_sur_le_lien_d_un_invite_signe_le_fil(self):
        demande = self._demande()
        ligne = demande.line_ids
        # La note s'écrit dans la langue de la session (Anne) : en_US ici,
        # pour lire le texte source.
        self.anne.lang = "en_US"
        self.authenticate("lien_anne", "lien_anne")
        reponse = self._poster(ligne, "/repondre", {"decision": "approved"})
        self.assertEqual(reponse.status_code, 303)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decided_by_id, self.anne)
        corps = "".join(demande.message_ids.mapped("body"))
        self.assertIn("Anne Collegue recorded, through the personal link "
                      "of Ines Invitee", corps)

    def test_un_collegue_est_renvoye_dans_odoo(self):
        demande = self._demande(lignes=[(self.anne.partner_id, True)])
        ligne = demande.line_ids
        page = self._get(self._url(ligne))
        self.assertEqual(page.status_code, 303)
        self.assertIn(f"/odoo/bf.approval.request/{demande.id}",
                      page.headers["Location"])
        # Avec un jeton CSRF valide (il tient à la session, pas à la page :
        # on le prend sur la page d'une ligne externe). Sans lui, la route
        # répondait 400 avant d'atteindre la garde, et l'essai ne la
        # mesurait pas.
        externe = self._demande().line_ids
        page = self._get(self._url(externe))
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        reponse = self.url_open(self._url(ligne, "/repondre"),
                                data={"decision": "approved",
                                      "csrf_token": csrf.group(1)},
                                allow_redirects=False)
        self.assertEqual(reponse.status_code, 303)
        self.assertIn("/odoo/bf.approval.request/", reponse.headers["Location"])
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")

    # ---------------------------------------------------------- répondre
    def test_approuver_par_le_lien_conclut_la_demande(self):
        demande = self._demande()
        ligne = demande.line_ids
        reponse = self._poster(ligne, "/repondre",
                               {"decision": "approved", "motif": "Parfait"})
        self.assertEqual(reponse.status_code, 303)
        ligne.invalidate_recordset()
        demande.invalidate_recordset()
        self.assertEqual(ligne.decision, "approved")
        self.assertEqual(ligne.answered_through, "link")
        self.assertFalse(ligne.decided_by_id)
        self.assertEqual(ligne.comment, "Parfait")
        self.assertTrue(ligne.sudo().answer_ip)
        self.assertEqual(demande.state, "approved")
        message = demande.message_ids.filtered(
            lambda m: "personal link" in (m.body or ""))
        self.assertEqual(message.author_id, self.invitee)
        page = self._get(self._url(ligne))
        self.assertIn("You approved", page.text)
        self.assertNotIn("I approve", page.text)
        # Un second envoi ne change rien.
        self.url_open(self._url(ligne, "/repondre"),
                      data={"decision": "changes", "motif": "Non"},
                      allow_redirects=False)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "approved")

    def test_correction_exige_un_motif(self):
        demande = self._demande(lignes=[(self.invitee, True),
                                        (self.autre, True)])
        ligne = self._ligne_de(demande, self.invitee)
        reponse = self._poster(ligne, "/repondre", {"decision": "changes"})
        self.assertEqual(reponse.status_code, 200)
        # Le message d'erreur exact : l'aide du champ, toujours affichée,
        # dit aussi « say what must change ».
        self.assertIn("To request changes, say what must change.",
                      reponse.text)
        self.assertNotIn("can no longer be given", reponse.text)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")
        self._poster(ligne, "/repondre", {"decision": "changes",
                                          "motif": "Corriger la date"})
        ligne.invalidate_recordset()
        demande.invalidate_recordset()
        self.assertEqual((ligne.decision, ligne.comment),
                         ("changes", "Corriger la date"))
        self.assertEqual(demande.state, "in_progress", "le tour continue")

    def test_reponse_inconnue_refusee(self):
        ligne = self._demande().line_ids
        self._poster(ligne, "/repondre", {"decision": "pending"})
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")

    def test_sans_jeton_csrf_refuse(self):
        ligne = self._demande().line_ids
        reponse = self.url_open(self._url(ligne, "/repondre"),
                                data={"decision": "approved"},
                                allow_redirects=False)
        self.assertEqual(reponse.status_code, 400)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")

    def test_demande_annulee_ou_close(self):
        demande = self._demande(
            lignes=[(self.invitee, True)],
            document_file=base64.b64encode(b"%PDF-1.4 x"),
            document_filename="pv.pdf")
        ligne = demande.line_ids
        demande.with_user(self.demandeur).action_cancel()
        page = self._get(self._url(ligne))
        self.assertIn("was cancelled", page.text)
        self.assertNotIn("I approve", page.text)
        self.assertEqual(self._get(self._url(ligne, "/document")).status_code,
                         404)
        self.url_open(self._url(ligne, "/repondre"),
                      data={"decision": "approved"}, allow_redirects=False)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")

    # -------------------------------------------------------- le document
    def test_document_telecharge_s_il_garde_son_empreinte(self):
        contenu = b"%PDF-1.4 proces-verbal de decembre"
        demande = self._demande(document_file=base64.b64encode(contenu),
                                document_filename="pv.pdf")
        ligne = demande.line_ids
        page = self._get(self._url(ligne))
        self.assertIn(hashlib.sha256(contenu).hexdigest(), page.text)
        piece = self._get(self._url(ligne, "/document"))
        self.assertEqual(piece.status_code, 200)
        self.assertEqual(piece.content, contenu)
        self.assertIn("attachment", piece.headers["Content-Disposition"])
        self.assertEqual(piece.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", piece.headers["Content-Security-Policy"])
        # Changé par-dessous (en sudo, hors des gardes) : plus servi.
        demande.sudo().document_file = base64.b64encode(b"autre chose")
        self.assertEqual(self._get(self._url(ligne, "/document")).status_code,
                         404)

    # ------------------------------------------------------------- le code
    def test_code_exige_lie_a_la_session(self):
        self._retenir_les_envois()
        demande = self._demande(require_code=True,
                                description="<p>Secret du CA</p>",
                                document_file=base64.b64encode(b"%PDF x"),
                                document_filename="pv.pdf")
        ligne = demande.line_ids
        page = self._get(self._url(ligne))
        self.assertIn("Check that it is you", page.text)
        self.assertIn("i***@example.org", page.text)
        self.assertNotIn("Secret du CA", page.text)
        self.assertNotIn("/document", page.text)
        self.assertEqual(self._get(self._url(ligne, "/document")).status_code,
                         404)
        # Ouvrir la page n'envoie rien : seul le clic le fait.
        self.assertFalse(self._courriels(self.invitee, "Verification code"))
        # Répondre sans le code : refusé.
        self._poster(ligne, "/repondre", {"decision": "approved"})
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")
        with patch(CHOIX, return_value="3"):
            envoi = self._poster(ligne, "/code/envoyer", {})
        self.assertIn("Code sent", envoi.text)
        self.assertTrue(self._courriels(self.invitee, "333333"))
        faux = self._poster(ligne, "/code", {"code": "123456"})
        self.assertIn("Wrong or expired code", faux.text)
        bon = self._poster(ligne, "/code", {"code": "333333"})
        self.assertEqual(bon.status_code, 303)
        page = self._get(self._url(ligne))
        self.assertIn("Secret du CA", page.text)
        self.assertIn("I approve", page.text)
        # Le même lien, dans un autre navigateur : le code est encore exigé.
        ailleurs = requests.Session()
        page = self._get(self._url(ligne), opener=ailleurs)
        self.assertIn("Check that it is you", page.text)
        self._poster(ligne, "/repondre", {"decision": "approved"},
                     opener=ailleurs)
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "pending")
        # Dans le navigateur vérifié : la réponse passe.
        self._poster(ligne, "/repondre", {"decision": "approved"})
        ligne.invalidate_recordset()
        self.assertEqual(ligne.decision, "approved")
        # La réponse donnée, l'autre navigateur n'en voit toujours rien :
        # ni la demande, ni le document, ni la réponse de l'invitée.
        page = self._get(self._url(ligne), opener=ailleurs)
        self.assertIn("Check that it is you", page.text)
        self.assertNotIn("Secret du CA", page.text)
        self.assertNotIn("You approved", page.text)
        self.assertEqual(self._get(self._url(ligne, "/document"),
                                   opener=ailleurs).status_code, 404)
