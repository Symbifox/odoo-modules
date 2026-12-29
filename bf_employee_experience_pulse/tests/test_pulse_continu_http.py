"""Le formulaire du continu, par HTTP : ce que la page accepte et refuse.

Les autres essais du
continu passent par une aide qui écrit au sas sans le contrôleur.
"""

import re

from odoo.tests.common import HttpCase, tagged

from .common import PulseCase

MOTIF_CSRF = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


@tagged("post_install", "-at_install")
class TestPulseContinuHttp(PulseCase, HttpCase):

    def setUp(self):
        super().setUp()
        Question = self.env["bf.ex.pulse.question"]
        metric = self.env["bf.ex.pulse.metric"].create({
            "name": "Format par la page", "code": "format_http"})
        self.q_choix = Question.create({
            "title": "Le bon format ?", "metric_id": metric.id, "question_kind": "choice",
            "choice_ids": [(0, 0, {"label": "Nécessaire", "value": 10, "sequence": 1}),
                           (0, 0, {"label": "Un courriel", "value": 0, "sequence": 2})],
        })
        self.q_texte = Question.create({
            "title": "Un mot ?", "metric_id": metric.id, "question_kind": "text"})
        self.choix_d_ailleurs = Question.create({
            "title": "Une autre question", "metric_id": metric.id, "question_kind": "choice",
            "choice_ids": [(0, 0, {"label": "Oui", "value": 7}),
                           (0, 0, {"label": "Non", "value": 3})],
        }).choice_ids[:1]
        self.campagne = self._campaign(
            name="Continu par la page", mode="continuous", weekly_cap=50,
            question_ids=[(6, 0, [self.q_choix.id, self.q_texte.id])])
        self.campagne.action_open()
        self.cles = ["series-http", "org-http", "company-%s" % self.company.id]
        self.invitation = self.campagne._bf_pulse_invite(
            self.employees[0], self.cles, "meeting.record,1")
        self.assertTrue(self.invitation)
        self.env.flush_all()

    def _page(self):
        return self.url_open("/pulse/%s" % self.invitation.token).text

    def _sas(self):
        return self.env["bf.ex.pulse.staging"].sudo().search([
            ("campaign_id", "=", self.campagne.id)])

    def test_une_reponse_complete_compte_dans_chaque_segment(self):
        oui = self.q_choix.choice_ids[0]
        self._envoyer_questions(self._page(), {self.q_choix: oui.id, self.q_texte: "Trop long."})
        lignes = self._sas()
        self.assertEqual(len(lignes), 2 * len(self.cles))
        self.assertEqual(set(lignes.mapped("segment_key")), set(self.cles))
        self.assertEqual(set(lignes.mapped("period")), {self.invitation.period_start})
        self.invitation.invalidate_recordset()
        self.assertTrue(self.invitation.used)
        self.assertTrue(self.invitation.sudo().commented)

    def _envoyer_questions(self, page, reponses):
        trouve = MOTIF_CSRF.search(page)
        self.assertTrue(trouve, "le formulaire ne porte pas de jeton CSRF")
        data = {"csrf_token": trouve.group(1)}
        data.update({"q%s" % q.id: v for q, v in reponses.items()})
        return self.url_open("/pulse/%s/repondre" % self.invitation.token, data=data)

    def _refusee(self):
        self.assertFalse(self._sas())
        self.invitation.invalidate_recordset()
        self.assertFalse(self.invitation.used)

    def test_le_commentaire_seul_ne_suffit_pas(self):
        """Les répondants se comptent sur les invitations : toute question qui
        se moyenne doit avoir sa réponse."""
        self._envoyer_questions(self._page(), {self.q_texte: "Seulement un mot."})
        self._refusee()

    def test_le_choix_d_une_autre_question_est_refuse(self):
        self._envoyer_questions(self._page(), {self.q_choix: self.choix_d_ailleurs.id})
        self._refusee()

    def test_une_periode_publiee_ferme_la_page_et_le_versement(self):
        page = self._page()
        self.campagne.published_until = self.campagne._period_bounds(
            self.invitation.period_start)[1]
        self.env.flush_all()
        self.assertIsNone(MOTIF_CSRF.search(self._page()), "le formulaire reste ouvert")
        self._envoyer_questions(page, {self.q_choix: self.q_choix.choice_ids[0].id})
        self._refusee()
