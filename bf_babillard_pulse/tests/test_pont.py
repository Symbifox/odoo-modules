# -*- coding: utf-8 -*-
from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPontPulse(TransactionCase):
    """Éprouvé sur des scores réels, pas sur le texte du code source.

    ⚠️ La première version lisait `inspect.getsource` pour vérifier que le
    domaine portait bien `is_displayable`. Un essai qui lit le source ne prouve
    rien : il passe si l'appel est mort, et il rougit si on reformate.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.axe = cls.env["bf.ex.pulse.metric"].search([], limit=1) or \
            cls.env["bf.ex.pulse.metric"].create({"name": "Charge de travail",
                                                  "code": "charge"})
        cls.autre_axe = cls.env["bf.ex.pulse.metric"].search([], limit=1, order="id desc")

    def _vague(self, nom="Vague d'essai"):
        return self.env["bf.ex.pulse.campaign"].create({
            "name": nom, "state": "open"})

    def _score(self, vague, axe, affichable, segment=False, score=7.5):
        return self.env["bf.ex.pulse.score"].sudo().create({
            "campaign_id": vague.id,
            "company_id": self.env.company.id,
            "metric_id": axe.id,
            "segment_key": segment,
            "period_start": fields.Date.subtract(
                fields.Date.context_today(self.env.user), days=90),
            "period_end": fields.Date.context_today(self.env.user),
            "respondent_count": 4 if affichable else 1,
            "score": score,
            "is_displayable": affichable,
        })

    def _carte(self, vague):
        return self.env["bf.babillard.post"].sudo().search([
            ("source_model", "=", "bf.ex.pulse.campaign"),
            ("source_res_id", "=", vague.id)])

    def test_un_score_affichable_paraît(self):
        vague = self._vague()
        self._score(vague, self.axe, affichable=True)
        vague.action_close()
        carte = self._carte(vague)
        self.assertEqual(len(carte), 1)
        # La carte s'écrit dans la langue de la maison, pas dans celle de
        # l'essai : comparer le nom anglais échouait sur toute base en fr_CA.
        langue = self.env["bf.babillard.post"]._langue_de_la_maison()
        self.assertIn(self.axe.with_context(lang=langue).name, carte.corps_html)

    def test_un_score_sous_le_seuil_ne_paraît_pas(self):
        """Le seuil du pulse reste la loi : sous le seuil, aucune carte."""
        vague = self._vague("Vague sans assez de réponses")
        self._score(vague, self.axe, affichable=False)
        vague.action_close()
        self.assertFalse(self._carte(vague))

    def test_aucun_segment_d_equipe_ne_paraît(self):
        """Un score par équipe se désanonymise par soustraction."""
        vague = self._vague("Vague par équipe")
        self._score(vague, self.axe, affichable=True, segment="atelier")
        vague.action_close()
        self.assertFalse(self._carte(vague))

    def test_la_carte_ne_porte_pas_le_score_brut_sous_le_seuil(self):
        vague = self._vague("Vague mixte")
        self._score(vague, self.axe, affichable=True, score=8.0)
        self._score(vague, self.axe, affichable=False, score=2.0, segment=False)
        vague.action_close()
        carte = self._carte(vague)
        self.assertIn("8.0", carte.corps_html)
        self.assertNotIn("2.0", carte.corps_html)

    # Boucle fermée : la carte rappelle ce qu'on s'était engagé à faire.

    def _vague_precedente(self):
        aujourd_hui = fields.Date.context_today(self.env.user)
        vague = self.env["bf.ex.pulse.campaign"].create({
            "name": "Vague d'avant", "state": "closed",
            "date_open": aujourd_hui, "date_close": aujourd_hui})
        self._score(vague, self.axe, affichable=True)
        return vague

    def test_la_carte_rappelle_les_engagements_de_l_entreprise(self):
        precedente = self._vague_precedente()
        self.env["bf.ex.pulse.commitment"].create({
            "campaign_id": precedente.id, "metric_id": self.axe.id,
            "heard": "La charge pèse", "action": "Une journée tampon"})
        vague = self._vague("Vague d'après")
        self._score(vague, self.axe, affichable=True)
        vague.action_close()
        carte = self._carte(vague)
        self.assertIn("Une journée tampon", carte.corps_html)

    def test_sans_engagement_la_carte_reste_la_meme(self):
        self._vague_precedente()
        vague = self._vague("Vague sans suite")
        self._score(vague, self.axe, affichable=True)
        vague.action_close()
        self.assertNotIn("Depuis le dernier pulse", self._carte(vague).corps_html)

    def test_une_campagne_continue_ne_pose_pas_de_carte(self):
        vague = self.env["bf.ex.pulse.campaign"].create({
            "name": "Continue", "state": "open", "mode": "continuous"})
        self._score(vague, self.axe, affichable=True)
        vague.action_close()
        self.assertFalse(self._carte(vague))

    def test_la_cle_reelle_d_une_vague_paraît(self):
        """🔴 Une vague écrit `company-<id>`, jamais une clé vide.

        Les essais d'avant fabriquaient des scores sans segment, que le pulse
        ne produit jamais : ils passaient, et aucune carte ne paraissait.
        """
        vague = self._vague("Vague à la clé réelle")
        self._score(vague, self.axe, affichable=True,
                    segment="company-%s" % vague.company_id.id)
        vague.action_close()
        self.assertTrue(self._carte(vague))

    def test_la_cle_d_un_departement_ne_paraît_pas(self):
        vague = self._vague("Vague au département")
        self._score(vague, self.axe, affichable=True, segment="dept-1")
        vague.action_close()
        self.assertFalse(self._carte(vague))
