"""Boucle fermée : ce qu'on a entendu, ce qu'on fait.

Éprouvé sur de vraies vagues : des réponses, une fermeture, la reconstruction
des scores par le cron, puis la page de la vague suivante.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests.common import HttpCase, tagged

from .common import PulseCase


class EngagementsCase(PulseCase):

    def _vague_fermee(self, nom="Vague précédente", jours=60, note=8, repondants=6):
        """Une vague ouverte il y a `jours` jours, `repondants` réponses, fermée."""
        vague = self._campaign(name=nom)
        vague.action_open()
        vague.date_open = fields.Date.context_today(vague) - timedelta(days=jours)
        for invitation in vague.invitation_ids[:repondants]:
            self._repondre(invitation, note=note)
        vague.action_close()
        return vague

    def _engagement(self, vague, **valeurs):
        vals = {
            "campaign_id": vague.id,
            "segment_key": "company-%s" % self.company.id,
            "metric_id": self.question_scale.metric_id.id,
            "heard": "La charge de fin de mois pèse",
            "action": "Une journée tampon avant la clôture",
        }
        vals.update(valeurs)
        return self.env["bf.ex.pulse.commitment"].create(vals)

    def _score_entreprise(self, vague):
        return self.env["bf.ex.pulse.score"].sudo().search([
            ("period_end", "=", vague.date_open),
            ("company_id", "=", self.company.id),
            ("metric_id", "=", self.question_scale.metric_id.id),
            # Une vague « toute l'entreprise » écrit `company-<id>`, jamais vide.
            ("segment_key", "=", "company-%s" % self.company.id),
        ])


@tagged("post_install", "-at_install")
class TestPulseEngagements(EngagementsCase):

    def test_un_engagement_repond_a_un_score_publie(self):
        vague = self._vague_fermee()
        score = self._score_entreprise(vague)
        self.assertTrue(score.is_displayable, "la vague d'essai doit franchir le seuil")
        engagement = self._engagement(vague)
        self.assertEqual(engagement.score_display, score.display_score)
        self.assertTrue(engagement.is_company_wide)

    def test_en_mode_departement_le_reste_n_est_pas_l_entreprise(self):
        """`company-<id>` d'une vague par département = les sans-département."""
        vague = self._campaign(name="Par département", segment_mode="department")
        self.assertNotIn("company-%s" % self.company.id, vague._company_wide_keys())

    def test_pas_d_engagement_sur_une_vague_ouverte(self):
        vague = self._campaign(name="Vague en cours")
        vague.action_open()
        with self.assertRaises(ValidationError):
            self._engagement(vague)

    def test_pas_d_engagement_sur_le_score_d_une_vague_encore_ouverte(self):
        """Le cron calcule les scores d'une vague ouverte : un score existe,
        affichable, et rien n'est encore publié."""
        vague = self._campaign(name="Vague en cours, déjà comptée")
        vague.action_open()
        for invitation in vague.invitation_ids[:6]:
            self._repondre(invitation, note=8)
        vague._flush_staged(force=True)
        self.env["bf.ex.pulse.score"]._rebuild_for_campaign(vague)
        self.assertTrue(self._score_entreprise(vague).is_displayable)
        with self.assertRaises(ValidationError):
            self._engagement(vague)

    def test_une_vague_fermee_le_jour_meme_ne_se_rappelle_pas_elle_meme(self):
        vague = self._vague_fermee(nom="Ouverte et fermée le même jour")
        vague.date_close = vague.date_open
        self._engagement(vague)
        self.assertFalse(self.env["bf.ex.pulse.commitment"]._since_last_time(vague))

    def test_pas_d_engagement_sous_le_seuil(self):
        """Sous le seuil, « ce qu'on a entendu » écrirait ce que le seuil retient."""
        vague = self._vague_fermee(nom="Trop peu de réponses", repondants=1)
        self.assertFalse(self._score_entreprise(vague).is_displayable)
        with self.assertRaises(ValidationError):
            self._engagement(vague)

    def test_pas_d_engagement_sur_un_segment_inconnu(self):
        vague = self._vague_fermee()
        with self.assertRaises(ValidationError):
            self._engagement(vague, segment_key="equipe-qui-n-existe-pas")

    def test_l_engagement_survit_a_la_reconstruction_des_scores(self):
        """Le cron efface et recrée les scores des vagues fermées."""
        vague = self._vague_fermee()
        engagement = self._engagement(vague)
        avant = self._score_entreprise(vague)
        affiche = engagement.score_display
        self.env["bf.ex.pulse.campaign"]._cron_flush_and_score()
        self.assertFalse(avant.exists(), "le cron devait recréer les lignes")
        engagement.invalidate_recordset()
        self.assertTrue(engagement.exists())
        self.assertEqual(engagement.score_display, affiche)

    def test_le_score_se_retrouve_quand_une_autre_vague_tient_la_fenetre(self):
        """Deux vagues ouvertes le même jour : les lignes vont à la plus récente."""
        vague = self._vague_fermee()
        jumelle = self._campaign(name="Vague jumelle")
        jumelle.action_open()
        jumelle.write({"date_open": vague.date_open})
        jumelle.action_close()
        self.assertEqual(self._score_entreprise(vague).campaign_id, jumelle)
        self.assertTrue(self._engagement(vague).score_display)

    def test_depuis_la_derniere_fois_montre_l_entreprise_seulement(self):
        vague = self._vague_fermee()
        score = self._score_entreprise(vague)
        entreprise = self._engagement(vague, segment_key=score.segment_key)
        # Un score d'équipe publié de la même fenêtre, et son engagement.
        equipe = score.copy({"segment_key": "dept-%s" % self.dept_a.id,
                             "segment_label": self.dept_a.name})
        engagement_equipe = self._engagement(
            vague, segment_key=equipe.segment_key, action="Un engagement d'équipe")
        self.assertFalse(engagement_equipe.is_company_wide)
        suivante = self._campaign(name="Vague suivante")
        suivante.action_open()
        depuis = self.env["bf.ex.pulse.commitment"]._since_last_time(suivante)
        self.assertEqual(depuis, entreprise)

    def test_depuis_la_derniere_fois_ignore_l_autre_societe(self):
        vague = self._vague_fermee()
        self._engagement(vague)
        autre = self.env["res.company"].create({"name": "Autre société (essai)"})
        self.env.user.company_ids |= autre
        suivante = self._campaign(name="Vague d'ailleurs", company_id=autre.id)
        self.assertFalse(
            self.env["bf.ex.pulse.commitment"]._since_last_time(suivante))

    def test_une_vague_ne_se_rappelle_pas_elle_meme(self):
        vague = self._vague_fermee()
        self._engagement(vague)
        self.assertFalse(self.env["bf.ex.pulse.commitment"]._since_last_time(vague))

    def test_le_bouton_du_score_prepare_l_engagement(self):
        vague = self._vague_fermee()
        action = self._score_entreprise(vague).action_new_commitment()
        engagement = self.env["bf.ex.pulse.commitment"].with_context(
            **action["context"]).create({"heard": "Entendu", "action": "Fait"})
        self.assertEqual(engagement.campaign_id, vague)
        self.assertTrue(engagement.is_company_wide)


@tagged("post_install", "-at_install")
class TestPulseEngagementsPage(EngagementsCase, HttpCase):

    def test_la_vague_suivante_rappelle_ce_qu_on_a_fait(self):
        vague = self._vague_fermee()
        self._engagement(vague, action="Une journée tampon avant la clôture")
        suivante = self._campaign(name="Vague suivante")
        suivante.action_open()
        self.env.cr.flush()
        page = self.url_open("/pulse/%s" % suivante.invitation_ids[0].token).text
        self.assertIn("Une journée tampon avant la clôture", page)
        self.assertIn("La charge de fin de mois pèse", page)

    def test_la_premiere_vague_ne_rappelle_rien(self):
        vague = self._campaign(name="Première vague")
        vague.action_open()
        self.env.cr.flush()
        page = self.url_open("/pulse/%s" % vague.invitation_ids[0].token).text
        self.assertNotIn('class="carte depuis"', page)
