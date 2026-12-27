"""La page d'invitation, jouée en HTTP comme l'invité la voit."""

import re
from datetime import timedelta

from odoo.tests.common import HttpCase, tagged

from .common import consentement, monter_decor, rencontre

TITRE_FR = "Enregistrement de la rencontre"
TITRE_EN = "Recording the meeting"


def _texte(reponse):
    """Le corps en UTF-8. Le cœur sert cette page en `text/html` SANS charset
    (`make_response` de `view_meeting`) : `requests` la lit alors en Latin-1,
    là où un navigateur suit le `<meta charset="utf-8">` de la page."""
    return reponse.content.decode("utf-8")


@tagged("post_install", "-at_install", "bf_calendar_privacy")
class TestPageInvitation(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        monter_decor(cls)

    def setUp(self):
        super().setUp()
        self.event = rencontre(self, timedelta(days=5), self.invitee | self.invite2)
        self.att = self.event.attendee_ids.filtered(lambda a: a.partner_id == self.invitee)
        self.att2 = self.event.attendee_ids.filtered(lambda a: a.partner_id == self.invite2)

    def _page(self, att):
        r = self.url_open("/calendar/meeting/view?token=%s&id=%s" % (att.access_token, self.event.id))
        self.assertEqual(r.status_code, 200)
        return _texte(r)

    def _repondre(self, att, choix, page=None):
        page = page or self._page(att)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return self.url_open(
            "/calendar/meeting/recording-consent?token=%s&id=%s" % (att.access_token, self.event.id),
            data={"csrf_token": csrf, "choice": choix})

    def _consentements(self, partenaire):
        return self.env["privacy.consent"].sudo().search([
            ("subject_partner_id", "=", partenaire.id),
            ("purpose_id.code", "=", "recording"),
        ])

    # ------------------------------------------------------------------
    def test_la_page_pose_la_question_dans_la_langue_de_l_invite(self):
        page = self._page(self.att)
        self.assertIn(TITRE_FR, page)
        self.assertIn('action="/calendar/meeting/recording-consent?token=', page)
        self.assertIn(TITRE_EN, self._page(self.att2))

    def test_j_accepte_consigne_l_accord_avec_sa_preuve(self):
        r = self._repondre(self.att, "grant")
        self.assertEqual(r.status_code, 200)
        consent = self._consentements(self.invitee)
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent.status, "granted")
        self.assertEqual(consent.collection_method, "portal")
        self.assertEqual(len(consent.evidence_ids), 1)
        self.assertIn("Vous avez accepté", _texte(r))
        self.assertNotIn('action="/calendar/meeting/recording-consent?token=', _texte(r))
        self.assertFalse(self._consentements(self.invite2), "L'autre invité n'a rien répondu.")

    def test_je_prefere_que_non_consigne_un_refus(self):
        self._repondre(self.att, "refuse")
        consent = self._consentements(self.invitee)
        self.assertEqual(consent.status, "refused")
        self.assertIn("ne soient pas enregistrées", self._page(self.att))

    def test_une_demande_en_attente_est_repondue_pas_doublee(self):
        demande = consentement(self, self.invitee, "pending")
        self._repondre(self.att, "grant")
        self.assertEqual(self._consentements(self.invitee), demande)
        self.assertEqual(demande.status, "granted")

    def test_repondre_deux_fois_ne_change_rien(self):
        page = self._page(self.att)
        self._repondre(self.att, "grant", page=page)
        self._repondre(self.att, "refuse", page=page)
        consent = self._consentements(self.invitee)
        self.assertEqual(len(consent), 1)
        self.assertEqual(consent.status, "granted")

    def test_un_get_ne_consigne_rien(self):
        r = self.url_open("/calendar/meeting/recording-consent?token=%s&id=%s&choice=grant"
                          % (self.att.access_token, self.event.id))
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(self._consentements(self.invitee))

    def test_mauvais_jeton_ne_consigne_rien(self):
        page = self._page(self.att)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = self.url_open("/calendar/meeting/recording-consent?token=faux&id=%s" % self.event.id,
                          data={"csrf_token": csrf, "choice": "grant"})
        self.assertIn(r.status_code, (400, 404))
        self.assertFalse(self._consentements(self.invitee))

    def test_session_d_un_autre_usager_ne_repond_pas_pour_l_invitee(self):
        """`auth="calendar"` : une invitation transférée à quelqu'un qui est
        connecté à son propre compte ne lui donne pas la parole de l'invitée."""
        from odoo.tests.common import new_test_user
        new_test_user(self.env, login="essai_portail2_archive", groups="base.group_portal",
                      partner_id=self.invite2.id)
        self.authenticate("essai_portail2_archive", "essai_portail2_archive")
        page = self._page(self.att2)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = self.url_open("/calendar/meeting/recording-consent?token=%s&id=%s"
                          % (self.att.access_token, self.event.id),
                          data={"csrf_token": csrf, "choice": "grant"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(self._consentements(self.invitee))
        # Témoin : avec SON jeton, la même session répond bien.
        r = self.url_open("/calendar/meeting/recording-consent?token=%s&id=%s"
                          % (self.att2.access_token, self.event.id),
                          data={"csrf_token": csrf, "choice": "grant"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self._consentements(self.invite2))

    def test_jeton_d_une_autre_rencontre_ne_consigne_rien(self):
        autre = rencontre(self, timedelta(days=6), self.invitee)
        page = self._page(self.att)
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = self.url_open("/calendar/meeting/recording-consent?token=%s&id=%s"
                          % (self.att.access_token, autre.id),
                          data={"csrf_token": csrf, "choice": "grant"})
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self._consentements(self.invitee))

    def test_sans_jeton_csrf_rien_n_est_consigne(self):
        self._page(self.att)
        r = self.url_open("/calendar/meeting/recording-consent?token=%s&id=%s"
                          % (self.att.access_token, self.event.id),
                          data={"choice": "grant"})
        self.assertNotEqual(r.status_code, 200)
        self.assertFalse(self._consentements(self.invitee))

    def test_pas_de_bloc_sur_une_invitation_recue(self):
        if "x_imip_uid" not in self.event._fields:
            self.skipTest("x_imip_uid absent")
        self.event.x_imip_uid = "essai-archive@exemple.org"
        self.assertNotIn(TITRE_FR, self._page(self.att))
