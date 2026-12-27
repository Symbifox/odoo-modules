"""Les deux pages de l'invité, jouées en HTTP comme il les voit.

La page de REFUS, ouverte par le lien personnel SIGNÉ de son courriel
d'invitation (`/calendar/meeting/recording/<invité>/<signature>`) : les
conditions lues dans la version scellée, les deux choix, le retour sur un
refus, et rien pour qui retouche le lien.

La page d'invitation du cœur (`/calendar/meeting/view`), ouverte par le jeton
d'agenda que tout employé lit : en mode « avis » elle informe, et n'offre
qu'un refus qui vaut pour cette rencontre.
"""

import json
import re
import xmlrpc.client
from datetime import timedelta

from odoo import fields
from odoo.tests.common import HttpCase, new_test_user, tagged

from .common_avis import (
    INV_EN, INV_FR, REF_EN, REF_FR, Sortants, consentement_avis, consentements_de,
    invite_de, lien_de, mode_avis, monter_decor_avis, rencontre_avis,
)

ROUTE = "/calendar/meeting/recording-consent"
GABARITS = ("bf_calendar_privacy.recording_refusal_page",
            "bf_calendar_privacy.invitation_page_recording_consent")


def _texte(reponse):
    """Le cœur sert sa page sans charset : `requests` la lirait en Latin-1."""
    return reponse.content.decode("utf-8")


def _csrf(page):
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


class _Pages(Sortants, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        monter_decor_avis(cls)

    def setUp(self):
        super().setUp()
        mode_avis(self)
        self.event = rencontre_avis(self, timedelta(days=5), self.invitee | self.invite2)
        self.att = invite_de(self.event, self.invitee)
        self.att2 = invite_de(self.event, self.invite2)

    # --- la page de refus, par le lien signé ---------------------------
    def _page(self, att, attendu=200, chemin=None):
        r = self.url_open(chemin or lien_de(att))
        self.assertEqual(r.status_code, attendu)
        return _texte(r)

    def _cliquer(self, att, choix, page=None, version=None, chemin=None, **champs):
        page = page or self._page(att)
        donnees = {"csrf_token": _csrf(page), "choice": choix,
                   "version": self.version.id if version is None else version}
        donnees.update(champs)
        return self.url_open(chemin or lien_de(att), data=donnees)

    # --- la page d'invitation du cœur, par le jeton d'agenda ------------
    def _page_du_coeur(self, att, event=None, attendu=200):
        r = self.url_open("/calendar/meeting/view?token=%s&id=%s" % (
            att.access_token, (event or self.event).id))
        self.assertEqual(r.status_code, attendu)
        return _texte(r)

    def _cliquer_au_coeur(self, att, choix, page=None, event=None):
        page = page or self._page_du_coeur(att)
        return self.url_open(
            "%s?token=%s&id=%s" % (ROUTE, att.access_token, (event or self.event).id),
            data={"csrf_token": _csrf(page), "choice": choix})

    def _taches(self, record):
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", record._name), ("res_id", "=", record.id)])


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestPageRefus(_Pages):

    def test_la_page_montre_les_conditions_scellees_dans_la_langue_de_l_invite(self):
        r = self.url_open(lien_de(self.att))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Cache-Control"), "no-store")
        self.assertEqual(r.headers.get("Referrer-Policy"), "no-referrer")
        page = _texte(r)
        self.assertIn(REF_FR, page)
        self.assertNotIn(REF_EN, page)
        self.assertNotIn(INV_FR, page, "le texte de l'invitation n'est pas celui de la page")
        self.assertIn('name="choice" value="no_report"', page)
        self.assertIn('name="choice" value="manual_report"', page)
        self.assertNotIn('name="choice" value="grant"', page, "rien à reprendre sans refus")
        self.assertIn('name="version" value="%d"' % self.version.id, page)
        self.assertIn('action="%s"' % lien_de(self.att), page)
        self.assertNotIn(self.att.access_token, page, "le jeton d'agenda n'est pas sur la page")
        self.assertIn(REF_EN, self._page(self.att2))

    def test_les_libelles_des_pages_suivent_la_langue_de_l_invite(self):
        """Le français des libellés vient du catalogue LIVRÉ : celui que la
        montée a laissé en base est effacé, le catalogue est rechargé, puis
        les deux pages sont lues en HTTP dans les deux langues."""
        vues = self.env["ir.ui.view"]
        for xmlid in GABARITS:
            vues |= self.env.ref(xmlid)
        self.env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = arch_db - 'fr_CA' WHERE id = ANY(%s)", [vues.ids])
        self.env.invalidate_all()
        self.env.registry.clear_cache("templates")
        self.assertIn("I refuse the recording: no meeting report", self._page(self.att),
                      "sans catalogue, la page de l'invitée française est en anglais")
        self.env["ir.module.module"]._load_module_terms(
            ["bf_calendar_privacy"], ["fr_CA"], overwrite=True)
        self.env.invalidate_all()
        self.env.registry.clear_cache("templates")
        page = self._page(self.att)
        for attendu in ("Je refuse l'enregistrement : aucun compte rendu",
                        "Je refuse l'enregistrement : compte rendu rédigé à la main",
                        "Enregistrement de la rencontre", "Version de l'avis :",
                        "Vous n'avez pas refusé l'enregistrement."):
            self.assertIn(attendu, page)
        for absent in ("no meeting report", "written by hand", "Notice version:"):
            self.assertNotIn(absent, page)
        page_en = self._page(self.att2)
        for attendu in ("I refuse the recording: no meeting report",
                        "I refuse the recording: meeting report written by hand",
                        "Recording of the meeting", "Notice version:",
                        "You have not refused the recording."):
            self.assertIn(attendu, page_en)
        for absent in ("aucun compte rendu", "Version de l"):
            self.assertNotIn(absent, page_en)
        # La page d'invitation du cœur, dans les deux langues aussi.
        coeur = self._page_du_coeur(self.att)
        for attendu in ("Je refuse l'enregistrement de cette rencontre : aucun compte rendu",
                        "Un refus fait sur cette page ne vaut que pour cette rencontre."):
            self.assertIn(attendu, coeur)
        self.assertNotIn("applies to this meeting only", coeur)
        coeur_en = self._page_du_coeur(self.att2)
        self.assertIn("A refusal made on this page applies to this meeting only.", coeur_en)
        self.assertNotIn("ne vaut que pour cette rencontre", coeur_en)
        # Après un refus, ce que la page dit AVANT le clic sur « J'ai changé d'avis ».
        self._cliquer(self.att, "no_report", page=page)
        refusee = self._page(self.att)
        for attendu in ("Votre refus vaut pour toutes nos rencontres avec vous",
                        "votre accord vaut pour toutes nos rencontres avec vous",
                        "365", "vous pouvez le retirer en tout temps",
                        "J'ai changé d'avis : j'accepte l'enregistrement"):
            self.assertIn(attendu, refusee)

    def test_un_clic_consigne_le_refus_son_choix_et_sa_preuve(self):
        reperes = self._reperes()
        r = self._cliquer(self.att, "no_report")
        self.assertEqual(r.status_code, 200)
        consent = consentements_de(self, self.invitee)
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent.status, "refused")
        self.assertTrue(consent.refused_at)
        self.assertEqual(consent.bf_recording_refusal_choice, "no_report")
        self.assertEqual(consent.bf_recording_event_id, self.event)
        self.assertEqual(consent.collection_method, "portal")
        self.assertEqual(consent.notice_version_id, self.version)
        self.assertEqual(consent.company_id, self.societe)
        self.assertEqual(consent.evidence_ids.mapped("evidence_type"), ["consent_refused"])
        self.assertTrue(consent.evidence_ids.ip_address, "la preuve porte la requête")
        self.assertEqual(consent.evidence_ids.request_method, "POST")
        self.assertIn(str(self.version.id), consent.evidence_ids.consent_snapshot)
        self.assertNotIn("Version de l'avis montrée", consent.evidence_ids.note or "")
        self.assertFalse(consentements_de(self, self.invite2), "l'autre invité n'a rien dit")
        etat = self.event._bf_recording_block_state()
        self.assertTrue(etat["blocked"])
        self.assertEqual(etat["refusals"][0]["choice"], "no_report")
        self.assertFalse(self.att.bf_recording_meeting_refusal_at,
                         "un refus au dossier n'a pas besoin de la marque de la rencontre")
        page = _texte(r)
        self.assertIn("bf-recording-state", page)
        self.assertNotIn('name="choice" value="no_report"', page)
        self.assertIn('name="choice" value="manual_report"', page)
        self.assertIn('name="choice" value="grant"', page)
        # L'organisateur est avisé, et personne d'autre.
        avis = self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event" and m.res_id == self.event.id)
        self.assertEqual(len(avis), 1)
        self.assertEqual(avis.partner_ids, self.organisateur.partner_id)
        # Rien ne vise quelqu'un d'autre que l'organisateur, que la
        # notification attende ou qu'elle soit déjà en file.
        self.assertFalse(
            (self._depuis(reperes, "mail.notification").res_partner_id
             | self._depuis(reperes, "mail.mail").recipient_ids)
            - self.organisateur.partner_id)
        self.assertFalse(any(c.email_to for c in self._depuis(reperes, "mail.mail")))
        self.assertFalse(self._depuis(reperes, "mail.message.schedule").mail_message_id - avis)
        self.assertFalse(self._taches(self.invitee), "aucune tâche : le refus est au dossier")

    def test_changer_de_choix_consigne_un_nouveau_refus(self):
        self._cliquer(self.att, "no_report")
        self._cliquer(self.att, "manual_report")
        consents = consentements_de(self, self.invitee)
        self.assertEqual(consents.mapped("status"), ["refused", "refused"])
        self.assertEqual(
            self.event._bf_recording_block_state()["refusals"][0]["choice"], "manual_report")
        # Le même choix, recliqué, ne s'empile pas.
        self._cliquer(self.att, "manual_report")
        self.assertEqual(len(consentements_de(self, self.invitee)), 2)

    def test_la_page_dit_la_portee_et_la_duree_avant_le_oui(self):
        """Point 11 (c). Avant le clic sur « J'ai changé d'avis », la page dit
        que l'accord vaut pour toutes les rencontres, et pour combien de temps
        (la durée de l'accord exprès est celle de la finalité)."""
        sans_refus = self._page(self.att2)
        self.assertNotIn("bf-recording-grant-scope", sans_refus)
        r = self._cliquer(self.att2, "manual_report", page=sans_refus)
        page = _texte(r)
        portee = page.split("bf-recording-grant-scope", 1)[1]
        avant_le_bouton = portee.split('name="choice" value="grant"', 1)[0]
        self.assertIn("applies to all our meetings with you", avant_le_bouton)
        self.assertIn("365", avant_le_bouton)
        self.assertIn("withdraw it at any time", avant_le_bouton)
        self.assertEqual(self.att2._bf_recording_notice_block()["validity_days"], 365)
        # Une finalité sans durée : la page dit qu'il n'y a pas de date de fin.
        self.finalite.sudo().default_validity_days = 0
        try:
            sans_duree = self._page(self.att2).split("bf-recording-grant-scope", 1)[1]
            self.assertIn("no end date", sans_duree)
            self.assertNotIn("365", sans_duree.split("</p>", 1)[0])
        finally:
            self.finalite.sudo().default_validity_days = 365

    def test_revenir_sur_un_refus_est_un_oui_expres(self):
        self._cliquer(self.att, "manual_report")
        r = self._cliquer(self.att, "grant")
        consents = consentements_de(self, self.invitee)
        self.assertEqual(consents.mapped("status"), ["refused", "granted"])
        oui = consents[-1]
        self.assertEqual(oui.consent_form, "express")
        self.assertEqual(oui.collection_method, "portal")
        self.assertEqual(oui.evidence_ids.mapped("evidence_type"), ["consent_granted"])
        self.assertTrue(oui.expires_at)
        self.assertFalse(self.event._bf_recording_block_state()["blocked"])
        self.assertNotIn('name="choice" value="grant"', _texte(r))

    def test_un_oui_sans_refus_ne_consigne_rien(self):
        self._cliquer(self.att, "grant")
        self.assertFalse(consentements_de(self, self.invitee))

    def test_refuser_retire_l_accord_en_vigueur(self):
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=40))
        self._cliquer(self.att, "no_report")
        self.assertEqual(accord.status, "withdrawn")
        self.assertIn("consent_withdrawn", accord.evidence_ids.mapped("evidence_type"))
        refus = consentements_de(self, self.invitee) - accord
        self.assertEqual(refus.status, "refused")
        etat = self.event._bf_recording_block_state()
        self.assertEqual(etat["refusals"][0]["choice"], "no_report", "le choix se lit sur le refus")

    def test_un_lien_retouche_ne_repond_pour_personne(self):
        """Point 12. La signature ne vaut que pour SON invité ; le jeton
        d'agenda du cœur, que tout employé lit, n'ouvre pas la page."""
        page = self._page(self.att)
        bonne = self.att._bf_recording_link_signature()
        retouches = (
            "/calendar/meeting/recording/%d/%s" % (self.att.id, self.att.access_token),
            "/calendar/meeting/recording/%d/%s" % (
                self.att.id, self.att2._bf_recording_link_signature()),
            "/calendar/meeting/recording/%d/%s" % (self.att2.id, bonne),
            "/calendar/meeting/recording/%d/%s" % (self.att.id, bonne[:-1]),
            "/calendar/meeting/recording/%d/%s" % (self.att.id, bonne + "0"),
            "/calendar/meeting/recording/%d/%s" % (self.att.id + 100000, bonne),
        )
        for chemin in retouches:
            with self.subTest(chemin=chemin.replace(bonne, "<signature>")):
                self._page(self.att, attendu=404, chemin=chemin)
                r = self._cliquer(self.att, "no_report", page=page, chemin=chemin)
                self.assertEqual(r.status_code, 404)
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertFalse(consentements_de(self, self.invite2))
        # Retirer puis réinviter la personne : l'ancien lien ne vaut plus.
        self.event.with_context(no_mail_to_attendees=True).write(
            {"partner_ids": [(3, self.invitee.id)]})
        self._page(self.att, attendu=404, chemin="/calendar/meeting/recording/%d/%s" % (
            self.att.id, bonne))
        # Son lien, sur sa rencontre, n'écrit que pour elle.
        self._cliquer(self.att2, "no_report")
        self.assertEqual(len(consentements_de(self, self.invite2)), 1)
        self.assertFalse(consentements_de(self, self.invitee))

    def test_un_choix_inconnu_est_une_requete_mal_faite(self):
        """Point 18. Une valeur non vide inconnue : 400, sur les deux routes,
        jamais un silence ; le même vocabulaire, normalisé, sur les deux."""
        page = self._page(self.att)
        coeur = self._page_du_coeur(self.att)
        for choix in ("zz", "refuser", "no-report", ""):
            with self.subTest(choix=choix):
                self.assertEqual(self._cliquer(self.att, choix, page=page).status_code, 400)
                self.assertEqual(
                    self._cliquer_au_coeur(self.att, choix, page=coeur).status_code, 400)
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertFalse(self.att.bf_recording_meeting_refusal_at)
        self.assertEqual(
            self._cliquer(self.att, "  Manual_Report ", page=page).status_code, 200)
        self.assertEqual(
            consentements_de(self, self.invitee).bf_recording_refusal_choice, "manual_report")
        self.assertEqual(
            self._cliquer_au_coeur(self.att2, " NO_REPORT").status_code, 200)
        self.assertEqual(self.att2.bf_recording_meeting_refusal_choice, "no_report")

    def test_un_refus_ne_se_perd_jamais(self):
        """Point 10. Version périmée, absente ou illisible : le refus se
        consigne quand même, et sa preuve dit ce que la page montrait. Le oui
        exprès, lui, exige la version en vigueur."""
        page = self._page(self.att)
        self._cliquer(self.att, "no_report", page=page, version=self.version.id + 9999)
        refus = consentements_de(self, self.invitee)
        self.assertEqual(refus.status, "refused")
        self.assertIn("Version de l'avis montrée par la page : aucune", refus.evidence_ids.note)
        self.assertIn(self.version.display_name, refus.evidence_ids.note)
        self.assertEqual(self._cliquer(
            self.att2, "manual_report", page=self._page(self.att2), version="zz").status_code, 200)
        self.assertEqual(consentements_de(self, self.invite2).status, "refused")
        # Une version neuve publiée pendant que la page était ouverte : la
        # personne y change son choix, avec la version que la page montrait.
        autre = rencontre_avis(self, timedelta(days=6), self.invitee)
        att = invite_de(autre, self.invitee)
        ouverte = self._page(att)
        ancienne = self.version
        neuve = self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.3", "body": ancienne.body,
            "effective_date": fields.Date.today()})
        self.notice.invalidate_recordset(["current_version_id"])
        self._cliquer(att, "manual_report", page=ouverte, version=ancienne.id)
        tous = consentements_de(self, self.invitee)
        self.assertEqual(tous.mapped("status"), ["refused", "refused"])
        dernier = tous[-1]
        self.assertEqual(dernier.bf_recording_refusal_choice, "manual_report")
        self.assertIn(ancienne.display_name, dernier.evidence_ids.note)
        self.assertIn(neuve.display_name, dernier.evidence_ids.note)
        # Le oui exprès avec la version périmée : rien, la page se recharge.
        self._cliquer(att, "grant", page=ouverte, version=ancienne.id)
        self.assertEqual(consentements_de(self, self.invitee), tous)
        self._cliquer(att, "grant", page=ouverte, version=neuve.id)
        self.assertEqual(
            consentements_de(self, self.invitee).mapped("status"),
            ["refused", "refused", "granted"])

    def test_un_refus_se_consigne_meme_le_mode_eteint_depuis(self):
        """Point 10. La page restée ouverte pendant que le mode a été éteint :
        le refus cliqué se consigne quand même."""
        page = self._page(self.att)
        mode_avis(self, False)
        self.assertIn("bf-recording-nothing", self._page(self.att))
        self.assertEqual(self._cliquer(self.att, "no_report", page=page).status_code, 200)
        self.assertEqual(consentements_de(self, self.invitee).status, "refused")

    def test_la_page_reste_ouverte_apres_le_debut(self):
        passee = rencontre_avis(self, -timedelta(hours=2), self.invitee)
        att = invite_de(passee, self.invitee)
        page = self._page(att)
        self.assertIn(REF_FR, page)
        self._cliquer(att, "no_report", page=page)
        self.assertEqual(consentements_de(self, self.invitee).status, "refused")
        self.assertTrue(passee._bf_recording_block_state()["blocked"])

    def test_qui_a_decline_peut_refuser_et_son_refus_tient(self):
        """Point 6. La page ne promet que ce qui est tenu : décliner puis
        refuser bloque la rencontre."""
        self.att.sudo().state = "declined"
        page = self._page(self.att)
        self.assertIn('name="choice" value="no_report"', page)
        self._cliquer(self.att, "no_report", page=page)
        self.assertEqual(consentements_de(self, self.invitee).status, "refused")
        self.assertTrue(self.event._bf_recording_block_state()["blocked"])

    def test_un_collegue_n_a_rien_a_repondre(self):
        interne = rencontre_avis(self, timedelta(days=5), self.collegue.partner_id | self.invitee)
        att = invite_de(interne, self.collegue.partner_id)
        self.assertFalse(att._bf_recording_block())
        self.assertFalse(att._bf_recording_notice_block())
        page = self._page(att)
        self.assertIn("bf-recording-nothing", page)
        self.assertNotIn('name="choice"', page)
        page_invitee = self._page(invite_de(interne, self.invitee))
        self.assertEqual(self._cliquer(att, "no_report", page=page_invitee).status_code, 200)
        self.assertFalse(consentements_de(self, self.collegue.partner_id))


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestPageInvitation(_Pages):
    """La page d'invitation du cœur, ouverte par le jeton d'agenda."""

    def test_la_page_du_coeur_informe_et_dit_sa_portee(self):
        page = self._page_du_coeur(self.att)
        self.assertIn(INV_FR, page)
        self.assertNotIn(INV_EN, page)
        self.assertNotIn(REF_FR, page, "les conditions sont sur la page du lien signé")
        self.assertIn('name="choice" value="no_report"', page)
        self.assertIn('name="choice" value="manual_report"', page)
        self.assertNotIn('name="choice" value="grant"', page)
        self.assertNotIn('name="choice" value="refuse"', page)
        self.assertIn("bf-recording-scope", page)
        self.assertNotIn(self.att._bf_recording_link_signature(), page,
                         "le lien signé n'est écrit que dans le courriel")
        self.assertIn(INV_EN, self._page_du_coeur(self.att2))

    def test_un_refus_au_coeur_ne_vaut_que_pour_la_rencontre(self):
        """Point 5, par la page du cœur. Le jeton d'agenda ne prouve pas qui
        répond : le refus bloque CETTE rencontre, le dossier reste intact, et
        une tâche demande à l'organisateur de confirmer."""
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=40))
        autre = rencontre_avis(self, timedelta(days=6), self.invitee)
        reperes = self._reperes()
        r = self._cliquer_au_coeur(self.att, "manual_report")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(accord.status, "granted", "l'accord exprès reste")
        self.assertEqual(consentements_de(self, self.invitee), accord)
        self.att.invalidate_recordset()
        self.assertTrue(self.att.bf_recording_meeting_refusal_at)
        self.assertEqual(self.att.bf_recording_meeting_refusal_choice, "manual_report")
        preuve = self.att.bf_recording_meeting_refusal_proof
        self.assertIn("page d'invitation (jeton d'agenda)", preuve)
        self.assertIn("adresse ", preuve)
        etat = self.event._bf_recording_block_state()
        self.assertEqual((etat["blocked"], etat["reason"]), (True, "refusal"))
        self.assertEqual(etat["refusals"][0]["choice"], "manual_report")
        self.assertEqual(etat, self.env["calendar.event"].with_user(
            self.garde).bf_recording_block_lookup(event_id=self.event.id))
        self.assertFalse(autre._bf_recording_block_state()["blocked"])
        tache = self._taches(self.invitee)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.organisateur)
        self.assertIn(self.event.name, tache.note)
        self.assertFalse(
            (self._depuis(reperes, "mail.notification").res_partner_id
             | self._depuis(reperes, "mail.mail").recipient_ids)
            - self.organisateur.partner_id)
        page = _texte(r)
        self.assertIn("bf-recording-state", page)
        self.assertNotIn('name="choice"', page.split("bf-recording-notice-page", 1)[1].split(
            "bf-recording-scope", 1)[0])
        # Recliquer, ou envoyer un accord : rien de plus.
        self._cliquer_au_coeur(self.att, "no_report", page=self._page_du_coeur(self.att2))
        self._cliquer_au_coeur(self.att, "grant", page=self._page_du_coeur(self.att2))
        self.assertEqual(self.att.bf_recording_meeting_refusal_choice, "manual_report")
        self.assertEqual(consentements_de(self, self.invitee), accord)
        self.assertEqual(len(self._taches(self.invitee)), 1)

    def test_le_lien_signe_confirme_ou_leve_le_refus_de_la_rencontre(self):
        """Point 5. Le lien personnel permet à la personne de confirmer son
        refus au dossier, ou de dire qu'elle est d'accord."""
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=40))
        self._cliquer_au_coeur(self.att, "no_report")
        self._cliquer_au_coeur(self.att2, "no_report")
        page = self._page(self.att)
        self.assertIn("A refusal was received for this meeting", self._page(self.att2))
        self.assertIn('name="choice" value="no_report"', page)
        self.assertIn('name="choice" value="grant"', page)
        # Elle confirme : le refus va au dossier, l'accord est retiré.
        self._cliquer(self.att, "no_report", page=page)
        self.assertEqual(accord.status, "withdrawn")
        refus = consentements_de(self, self.invitee) - accord
        self.assertEqual(refus.status, "refused")
        self.assertTrue(self.att._bf_recording_notice_block()["on_file"])
        confirmee = self._page(self.att)
        self.assertNotIn('name="choice" value="no_report"', confirmee)
        self.assertIn('name="choice" value="manual_report"', confirmee)
        # L'autre dit qu'il est d'accord : le oui exprès lève la marque.
        self._cliquer(self.att2, "grant")
        self.att2.invalidate_recordset()
        self.assertFalse(self.att2.bf_recording_meeting_refusal_at)
        self.assertTrue(self.att2.bf_recording_meeting_refusal_proof, "la preuve reste")
        self.assertEqual(consentements_de(self, self.invite2).status, "granted")
        self.assertEqual(
            [l["partner_id"] for l in self.event._bf_recording_block_state()["refusals"]],
            [self.invitee.id])

    def test_le_jeton_d_un_autre_ne_repond_pour_personne(self):
        autre = rencontre_avis(self, timedelta(days=6), self.invite2)
        page = self._page_du_coeur(self.att)
        # Le jeton de l'invitée, sur une rencontre où elle n'est pas : introuvable.
        r = self._cliquer_au_coeur(self.att, "no_report", page=page, event=autre)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(invite_de(autre, self.invite2).bf_recording_meeting_refusal_at)
        self.assertFalse(self.att.bf_recording_meeting_refusal_at)
        self._page_du_coeur(self.att, event=autre, attendu=404)
        self._cliquer_au_coeur(self.att, "no_report", page=page)
        self.att.invalidate_recordset()
        self.assertTrue(self.att.bf_recording_meeting_refusal_at)
        self.assertFalse(self.att2.bf_recording_meeting_refusal_at)
        self.assertIn('name="choice" value="no_report"', self._page_du_coeur(self.att2))

    def test_en_mode_herite_la_page_pose_la_question_d_avant(self):
        mode_avis(self, False)
        page = self._page_du_coeur(self.att)
        self.assertNotIn(INV_FR, page)
        self.assertNotIn("bf-recording-notice-page", page)
        self.assertNotIn('name="choice" value="no_report"', page)
        self.assertIn('name="choice" value="grant"', page)
        self.assertIn('name="choice" value="refuse"', page)
        self.assertIn("J'accepte", page)
        self.assertEqual(self._cliquer_au_coeur(self.att, "zz", page=page).status_code, 400)
        self.assertFalse(consentements_de(self, self.invitee))
        self._cliquer_au_coeur(self.att, "grant", page=page)
        self.assertEqual(consentements_de(self, self.invitee).status, "granted")
        self.assertFalse(self.att.bf_recording_meeting_refusal_at)
        self._cliquer_au_coeur(self.att2, "refuse", page=self._page_du_coeur(self.att2))
        self.assertEqual(consentements_de(self, self.invite2).status, "refused")
        self.assertFalse(self.att2.bf_recording_meeting_refusal_at,
                         "en mode hérité, la réponse va au registre comme avant")


@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestPortailHttp(_Pages):
    """Point 2, en HTTP réel : un compte portail invité à la rencontre ne lit
    pas les refus des autres invités, mode ÉTEINT compris."""

    def _lire(self, event, champs):
        r = self.url_open(
            "/web/dataset/call_kw/calendar.event/read",
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {
                "model": "calendar.event", "method": "read",
                "args": [[event.id], champs], "kwargs": {}}}),
            headers={"Content-Type": "application/json"})
        self.assertEqual(r.status_code, 200)
        return r.json(), r.text

    def test_le_contrat_leve_une_erreur_d_acces_par_xmlrpc(self):
        """Le processeur compte sur le code de faute XML-RPC 4 (`AccessError`,
        pas `UserError`) : pour un appelant qui n'est pas un usager interne,
        et pour un usager interne sans le droit de garde qui envoie des
        adresses."""
        portail = new_test_user(
            self.env, login="zz_portail_rpc_avis", groups="base.group_portal",
            email="zz-portail-rpc-avis@example.invalid")
        event = rencontre_avis(self, timedelta(hours=3), self.invitee | portail.partner_id)
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        self.env.flush_all()

        def appeler(usager, **criteres):
            return self.xmlrpc_object.execute_kw(
                self.env.cr.dbname, usager.id, usager.login,
                "calendar.event", "bf_recording_block_lookup", [], criteres)

        for usager, criteres in ((portail, {"event_id": event.id}),
                                 (self.collegue, {"emails": [self.invitee.email]}),
                                 (self.collegue, {"event_id": event.id,
                                                  "emails": [self.invitee.email]})):
            with self.subTest(usager=usager.login, criteres=sorted(criteres)):
                with self.assertRaises(xmlrpc.client.Fault) as faute:
                    appeler(usager, **criteres)
                self.assertEqual(faute.exception.faultCode, 4)
                self.assertNotIn(self.invitee.name, faute.exception.faultString)
        sans_noms = appeler(self.collegue, event_id=event.id)
        self.assertEqual(sans_noms, {
            "blocked": True, "event_id": event.id, "refusals": [], "reason": "refusal"})
        avec_noms = appeler(
            self.garde, event_id=event.id, emails=[self.invitee.email],
            start=fields.Datetime.to_string(event.start),
            stop=fields.Datetime.to_string(event.stop))
        self.assertEqual(avec_noms["reason"], "refusal")
        self.assertEqual([l["name"] for l in avec_noms["refusals"]], [self.invitee.name])

    def test_le_portail_ne_lit_ni_le_blocage_ni_les_noms(self):
        for actif in (False, True):
            with self.subTest(mode_avis=actif):
                mode_avis(self, actif)
                login = "zz_portail_http_%d_avis" % actif
                portail = new_test_user(
                    self.env, login=login, groups="base.group_portal",
                    email="%s@example.invalid" % login.replace("_", "-"))
                refusante = self.env["res.partner"].create({
                    "name": "zz refusante %d avis" % actif,
                    "email": "zz-refusante-%d-avis@example.invalid" % actif})
                event = rencontre_avis(
                    self, timedelta(days=3), refusante | portail.partner_id)
                consentement_avis(
                    self, refusante, "refused", bf_recording_refusal_choice="no_report")
                self.env.flush_all()
                self.authenticate(login, login)
                lu, _brut = self._lire(event, ["name"])
                self.assertEqual(lu["result"][0]["name"], event.name,
                                 "le compte portail lit bien sa rencontre")
                for champ in ("bf_recording_blocked", "bf_recording_refusal_details",
                              "bf_recording_banner"):
                    reponse, brut = self._lire(event, [champ])
                    self.assertNotIn("result", reponse, champ)
                    self.assertEqual(reponse["error"]["data"]["name"],
                                     "odoo.exceptions.AccessError", champ)
                    self.assertNotIn(refusante.name, brut)
                    self.assertNotIn("no_report", brut)
                self.logout()
                self.assertTrue(event.with_user(self.organisateur).bf_recording_blocked)
