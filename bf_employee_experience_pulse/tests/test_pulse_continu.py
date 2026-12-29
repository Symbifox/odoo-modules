"""Campagne continue (18.0.1.3.0).

Ce que ces essais tiennent, dans l'ordre où une erreur coûterait le plus :

1. une personne qui répond cinq fois ne franchit pas seule un seuil de cinq ;
2. un segment publié ne laisse pas lire un voisin par soustraction ;
3. rien ne se publie tant que la période n'est pas close, puis une seule fois ;
4. un lien dont la période est publiée n'accepte plus de réponse ;
5. un résultat nominatif ne se lit que par qui le réglage désigne.
"""

from datetime import date, timedelta

import psycopg2

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from odoo.addons.bf_employee_experience_pulse.controllers.main import PulseController

from .common import PulseCase

JOUR = date(2026, 11, 12)


@tagged("post_install", "-at_install")
class TestPulseContinu(PulseCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.metric_format = cls.env["bf.ex.pulse.metric"].create({
            "name": "Format d'essai", "code": "format_essai",
        })
        cls.question_choix = cls.env["bf.ex.pulse.question"].create({
            "title": "Le bon format ?",
            "metric_id": cls.metric_format.id,
            "question_kind": "choice",
            "choice_ids": [
                (0, 0, {"label": "Nécessaire", "value": 10, "sequence": 1}),
                (0, 0, {"label": "Un courriel aurait suffi", "value": 0,
                        "sequence": 2, "is_flag": True}),
            ],
        })
        cls.choix_oui, cls.choix_courriel = cls.question_choix.choice_ids
        cls.question_commentaire = cls.env["bf.ex.pulse.question"].create({
            "title": "Un mot ?",
            "metric_id": cls.metric_format.id,
            "question_kind": "text",
        })
        # Douze personnes de plus : il en faut assez pour publier deux
        # organisateurs au-dessus du seuil et un reste.
        cls.employees |= cls.env["hr.employee"].create([
            {"name": "Renfort %02d" % i, "company_id": cls.company.id,
             "work_email": "renfort%02d@exemple.test" % i}
            for i in range(1, 13)
        ])
        cls.org_a = cls.env["res.users"].create({
            "name": "Organisatrice A", "login": "pulse-org-a",
            "company_ids": [(6, 0, [cls.company.id])], "company_id": cls.company.id,
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.org_b = cls.env["res.users"].create({
            "name": "Organisateur B", "login": "pulse-org-b",
            "company_ids": [(6, 0, [cls.company.id])], "company_id": cls.company.id,
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.rh = cls.env["res.users"].create({
            "name": "RH continu", "login": "pulse-rh-continu",
            "company_ids": [(6, 0, [cls.company.id])], "company_id": cls.company.id,
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("hr.group_hr_user").id])],
        })

    def setUp(self):
        super().setUp()
        cie = "company-%s" % self.company.id
        org_a, org_b = "org-%s" % self.org_a.id, "org-%s" % self.org_b.id
        parents = {org_a: cie, org_b: cie, "series-a1": org_a}
        proprietaires = {org_a: self.org_a, org_b: self.org_b, "series-a1": self.org_a}
        Campaign = type(self.env["bf.ex.pulse.campaign"])

        def parent(campagne, cle):
            return parents.get(cle)

        def acces(campagne, cle):
            user = proprietaires.get(cle)
            if not user:
                return {"owner_user_id": False, "reader_user_ids": [],
                        "hr_visible": True}
            return {"owner_user_id": user.id, "reader_user_ids": [],
                    "hr_visible": campagne.reader_scope == "hr"}

        self.patch(Campaign, "_segment_parent", parent)
        self.patch(Campaign, "_segment_access", acces)
        self.cie, self.cle_a, self.cle_b = cie, org_a, org_b

    # ------------------------------------------------------------------

    def _continue(self, **overrides):
        vals = {
            "name": "Rencontres d'essai",
            "mode": "continuous",
            "weekly_cap": 50,
            "question_ids": [(6, 0, [self.question_choix.id,
                                     self.question_commentaire.id])],
        }
        vals.update(overrides)
        campagne = self._campaign(**vals)
        campagne.action_open()
        campagne.date_open = JOUR.replace(day=1)
        return campagne

    def _inviter(self, campagne, personnes, cles, occurrence, jour=JOUR):
        with self._aujourdhui(jour):
            return campagne._bf_pulse_invite(personnes, cles, occurrence,
                                             event_date=jour)

    def _aujourdhui(self, jour):
        from unittest.mock import patch
        return patch("odoo.fields.Date.context_today", lambda *a, **k: jour)

    def _repondre_continu(self, invitation, choix, texte=None):
        """Même écriture que le contrôleur : une ligne par segment."""
        lignes = []
        for cle in invitation._segment_keys():
            commun = {
                "campaign_id": invitation.campaign_id.id,
                "token": invitation.token,
                "segment_key": cle,
                "period": invitation.period_start,
            }
            lignes.append(dict(commun, question_id=self.question_choix.id,
                               value_scale=choix.value,
                               value_choice_id=choix.id))
            if texte:
                lignes.append(dict(commun, question_id=self.question_commentaire.id,
                                   value_text=texte))
        invitation.write({"used": True, "commented": bool(texte)})
        return self.env["bf.ex.pulse.staging"].create(lignes)

    def _publier(self, campagne, jour=date(2026, 12, 20)):
        with self._aujourdhui(jour):
            campagne._publish_due_periods()
        return self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id)])

    def _score(self, scores, cle):
        return scores.filtered(
            lambda s: s.segment_key == cle and s.metric_id == self.metric_format)

    # 1. Des personnes, pas des lignes -----------------------------------

    def test_une_personne_qui_repond_cinq_fois_ne_franchit_pas_le_seuil(self):
        campagne = self._continue()
        seule = self.employees[0]
        for n in range(6):
            invitation = self._inviter(campagne, seule, [self.cle_a, self.cie],
                                       "meeting.record,%s" % n)
            self._repondre_continu(invitation, self.choix_courriel, texte="Encore moi %s" % n)
        scores = self._publier(campagne)
        ligne = self._score(scores, self.cle_a)
        self.assertEqual(ligne.respondent_count, 1)
        self.assertFalse(ligne.is_displayable)
        self.assertFalse(ligne.verbatims_displayable)
        self.assertFalse(ligne.distribution_html)
        self.assertEqual(ligne.flag_share, 0.0)

    def test_cinq_personnes_distinctes_publient_avec_repartition(self):
        campagne = self._continue()
        for i, employe in enumerate(self.employees[:5]):
            invitation = self._inviter(campagne, employe, [self.cle_a, self.cie],
                                       "meeting.record,1")
            self._repondre_continu(
                invitation, self.choix_courriel if i < 2 else self.choix_oui)
        ligne = self._score(self._publier(campagne), self.cle_a)
        self.assertEqual(ligne.respondent_count, 5)
        self.assertTrue(ligne.is_displayable)
        self.assertEqual(round(ligne.flag_share), 40)
        self.assertIn("Un courriel aurait suffi", ligne.distribution_html)

    def test_un_resultat_se_nomme_par_son_axe_et_sa_periode(self):
        """Le fil d'Ariane d'un résultat dit ce qu'il mesure, pas son identifiant."""
        campagne = self._continue()
        for employe in self.employees[:5]:
            invitation = self._inviter(campagne, employe, [self.cle_a, self.cie],
                                       "meeting.record,1")
            self._repondre_continu(invitation, self.choix_oui)
        ligne = self._score(self._publier(campagne), self.cle_a)
        self.assertNotIn("bf.ex.pulse.score", ligne.display_name)
        self.assertIn(ligne.metric_id.name, ligne.display_name)
        self.assertIn(ligne.period_start.strftime("%Y-%m"), ligne.display_name)

    # 2. Masquage par complément -----------------------------------------

    def test_un_voisin_ne_se_lit_pas_par_soustraction(self):
        """Société 6, A 5, B 1 : publier A laisserait lire B (société − A)."""
        campagne = self._continue()
        for employe in self.employees[:5]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        inv = self._inviter(campagne, self.employees[5], [self.cle_b, self.cie],
                            "meeting.record,2")
        self._repondre_continu(inv, self.choix_courriel)
        scores = self._publier(campagne)
        self.assertTrue(self._score(scores, self.cie).is_displayable)
        self.assertFalse(self._score(scores, self.cle_a).is_displayable,
                         "A publié laisse lire B par soustraction")
        self.assertFalse(self._score(scores, self.cle_b).is_displayable)

    def test_un_reste_de_cinq_personnes_ne_masque_rien(self):
        campagne = self._continue()
        for employe in self.employees[:5]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        for employe in self.employees[5:10]:
            inv = self._inviter(campagne, employe, [self.cle_b, self.cie], "meeting.record,2")
            self._repondre_continu(inv, self.choix_courriel)
        scores = self._publier(campagne)
        for cle in (self.cie, self.cle_a, self.cle_b):
            self.assertTrue(self._score(scores, cle).is_displayable, cle)

    def test_le_reste_direct_d_un_parent_compte(self):
        """Une série de 5 et une rencontre hors série d'une personne : A − série = elle."""
        campagne = self._continue()
        for employe in self.employees[:5]:
            inv = self._inviter(campagne, employe, ["series-a1", self.cle_a, self.cie],
                                "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        inv = self._inviter(campagne, self.employees[5], [self.cle_a, self.cie],
                            "meeting.record,2")
        self._repondre_continu(inv, self.choix_courriel)
        scores = self._publier(campagne)
        self.assertTrue(self._score(scores, self.cle_a).is_displayable)
        self.assertFalse(self._score(scores, "series-a1").is_displayable,
                         "la série publiée laisse lire la rencontre hors série")

    def test_les_commentaires_se_masquent_aussi_par_complement(self):
        """Société 7 plumes, A 5 (scores publiés), B 2 plumes (score masqué)."""
        campagne = self._continue()
        for employe in self.employees[:5]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui, texte="Avis A")
        for employe in self.employees[5:10]:
            inv = self._inviter(campagne, employe, [self.cle_b, self.cie], "meeting.record,2")
            texte = "Avis B" if employe in self.employees[5:7] else None
            self._repondre_continu(inv, self.choix_oui, texte=texte)
        scores = self._publier(campagne)
        self.assertTrue(self._score(scores, self.cle_a).is_displayable)
        self.assertFalse(self._score(scores, self.cle_a).verbatims_displayable,
                         "les commentaires de A laissent lire ceux de B par soustraction")

    # 3. Publication par période close -----------------------------------

    def test_rien_ne_se_publie_pendant_la_periode(self):
        campagne = self._continue()
        for employe in self.employees[:6]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        with self._aujourdhui(JOUR + timedelta(days=3)):
            self.env["bf.ex.pulse.campaign"]._cron_flush_and_score()
        self.assertFalse(self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id)]))
        # Fin de novembre + 7 jours de grâce : le 7 décembre, pas encore.
        self.assertFalse(self._publier(campagne, date(2026, 12, 7)))
        self.assertTrue(self._publier(campagne, date(2026, 12, 8)))
        self.assertEqual(campagne.published_until, date(2026, 11, 30))

    def test_une_periode_ne_se_publie_qu_une_fois(self):
        campagne = self._continue()
        for employe in self.employees[:6]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        premiers = self._publier(campagne)
        seconds = self._publier(campagne, date(2026, 12, 21))
        self.assertEqual(premiers, seconds, "la période a été recalculée")

    def test_le_cron_ne_recalcule_pas_les_vagues_avec_le_continu(self):
        vague = self._campaign()
        vague.action_open()
        campagne = self._continue()
        for employe in self.employees[:6]:
            inv = self._inviter(campagne, employe, [self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        self._publier(campagne)
        vague._rebuild_scores()
        scores_vague = self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", vague.id)])
        self.assertNotIn(self.metric_format, scores_vague.mapped("metric_id"))
        self.assertTrue(self._score(self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id)]), self.cie))

    # 4. Invitations ------------------------------------------------------

    def test_une_invitation_par_evenement_et_par_personne(self):
        campagne = self._continue()
        premiere = self._inviter(campagne, self.employees[:3], [self.cie], "meeting.record,1")
        self.assertEqual(len(premiere), 3)
        self.assertFalse(self._inviter(campagne, self.employees[:3], [self.cie],
                                       "meeting.record,1"))
        autre = self._inviter(campagne, self.employees[:3], [self.cie], "meeting.record,2")
        self.assertEqual(len(autre), 3)
        self.assertEqual(premiere[0].period_start, date(2026, 11, 1))
        self.assertEqual(premiere[0].occurrence_key, "meeting.record,1")

    def test_une_vague_refuse_toujours_deux_invitations_d_une_personne(self):
        vague = self._campaign()
        vague.action_open()
        invitation = vague.invitation_ids[0]
        with mute_logger("odoo.sql_db"), self.assertRaises(psycopg2.IntegrityError), \
                self.env.cr.savepoint():
            self.env["bf.ex.pulse.invitation"].sudo().create({
                "campaign_id": vague.id,
                "employee_id": invitation.employee_id.id,
                "token": "jeton-en-double",
            })

    def test_le_plafond_de_la_semaine_tient(self):
        campagne = self._continue(weekly_cap=2)
        personne = self.employees[0]
        recues = self.env["bf.ex.pulse.invitation"]
        for n in range(4):
            recues |= self._inviter(campagne, personne, [self.cie], "meeting.record,%s" % n)
        self.assertEqual(len(recues), 2)
        # Sept jours plus tard, la fenêtre est passée.
        plus_tard = self._inviter(campagne, personne, [self.cie], "meeting.record,9",
                                  jour=JOUR + timedelta(days=7))
        self.assertEqual(len(plus_tard), 1)

    def test_pas_d_invitation_dans_une_periode_publiee(self):
        campagne = self._continue()
        campagne.published_until = date(2026, 11, 30)
        self.assertFalse(self._inviter(campagne, self.employees[:2], [self.cie],
                                       "meeting.record,1"))

    def test_le_lien_se_ferme_avec_la_periode(self):
        campagne = self._continue()
        invitation = self._inviter(campagne, self.employees[0], [self.cie], "meeting.record,1")
        self.assertFalse(PulseController._periode_publiee(invitation))
        campagne.published_until = date(2026, 11, 30)
        self.assertTrue(PulseController._periode_publiee(invitation))

    def test_les_questions_d_une_campagne_ouverte_sont_figees(self):
        campagne = self._continue()
        # Par RH, pas en superutilisateur : seule la publication l'est.
        with self.assertRaises(UserError):
            campagne.with_user(self.rh).question_ids = [(4, self.question_scale.id)]

    def test_une_vague_garde_ses_questions_modifiables_par_le_code(self):
        """Le gel ne vise que le continu : les vagues gardent leur comportement."""
        vague = self._campaign()
        vague.action_open()
        vague.question_ids = [(4, self.question_text.id)]

    # 5. Lecture ----------------------------------------------------------

    def _publier_deux_organisateurs(self, **overrides):
        campagne = self._continue(**overrides)
        for employe in self.employees[:5]:
            inv = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(inv, self.choix_oui)
        for employe in self.employees[5:10]:
            inv = self._inviter(campagne, employe, [self.cle_b, self.cie], "meeting.record,2")
            self._repondre_continu(inv, self.choix_courriel)
        self._publier(campagne)
        return campagne

    def _lisibles(self, user, campagne):
        lignes = self.env["bf.ex.pulse.score"].with_user(user).search([
            ("campaign_id", "=", campagne.id)])
        return set(lignes.mapped("segment_key"))

    def test_l_organisateur_lit_le_sien_et_pas_celui_du_voisin(self):
        campagne = self._publier_deux_organisateurs()
        self.env.invalidate_all()
        self.assertEqual(self._lisibles(self.org_a, campagne), {self.cle_a})
        self.assertEqual(self._lisibles(self.org_b, campagne), {self.cle_b})

    def test_rh_lit_la_societe_et_pas_les_organisateurs_par_defaut(self):
        campagne = self._publier_deux_organisateurs()
        self.env.invalidate_all()
        self.assertEqual(self._lisibles(self.rh, campagne), {self.cie})

    def test_rh_lit_les_organisateurs_quand_l_organisation_l_ouvre(self):
        campagne = self._publier_deux_organisateurs(reader_scope="hr")
        self.env.invalidate_all()
        self.assertEqual(self._lisibles(self.rh, campagne),
                         {self.cie, self.cle_a, self.cle_b})

    def test_le_score_brut_reste_illisible_pour_l_organisateur(self):
        campagne = self._publier_deux_organisateurs()
        self.env.invalidate_all()
        ligne = self.env["bf.ex.pulse.score"].with_user(self.org_a).search([
            ("campaign_id", "=", campagne.id)], limit=1)
        lu = ligne.read(["score_publie", "display_score", "flag_share"])[0]
        self.assertNotIn("score", lu)
        with self.assertRaises(AccessError):
            ligne.read(["score"])

    # 6. Promesses de lecture et masquage ------------------------------

    def test_le_calendrier_d_une_campagne_ouverte_est_fige(self):
        """Passer au trimestre ou effacer `published_until` republiait une période."""
        campagne = self._continue()
        par_rh = campagne.with_user(self.rh)
        for vals in ({"period_kind": "quarter"}, {"published_until": False},
                     {"date_open": date(2026, 1, 1)}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                par_rh.write(vals)

    def test_la_publication_avance_published_until_malgre_le_gel(self):
        campagne = self._continue()
        invitation = self._inviter(campagne, self.employees[0], [self.cie], "meeting.record,1")
        self._repondre_continu(invitation, self.choix_oui)
        self._publier(campagne)
        self.assertEqual(campagne.published_until, date(2026, 11, 30))

    def test_la_lecture_se_resserre_mais_ne_se_relache_pas(self):
        campagne = self._continue(reader_scope="manager")
        par_rh = campagne.with_user(self.rh)
        with self.assertRaises(UserError):
            par_rh.reader_scope = "hr"
        par_rh.reader_scope = "owner"
        self.assertEqual(campagne.reader_scope, "owner")

    def test_une_reponse_tardive_ne_quitte_jamais_le_sas(self):
        """Arrivée pendant la publication, elle changerait un score déjà lu."""
        campagne = self._continue()
        invitations = [self._inviter(campagne, e, [self.cie], "meeting.record,1")
                       for e in self.employees[:6]]
        for invitation in invitations[:5]:
            self._repondre_continu(invitation, self.choix_oui)
        avant = self._score(self._publier(campagne), self.cie)
        tardive = self._repondre_continu(invitations[5], self.choix_courriel)
        with self._aujourdhui(date(2026, 12, 21)):
            campagne._flush_staged(force=True)
        self.assertFalse(tardive.exists(), "la ligne tardive doit être écartée")
        self.assertFalse(self.env["bf.ex.pulse.answer"].sudo().search([
            ("campaign_id", "=", campagne.id), ("value_choice_id", "=", self.choix_courriel.id)]))
        self.assertEqual(avant.respondent_count, 5)

    def test_une_personne_par_segment_et_par_periode(self):
        """`once_per_key` : huit rencontres, une seule réponse qui pèse."""
        campagne = self._continue()
        personne = self.employees[0]
        premiere = campagne._bf_pulse_invite(
            personne, [self.cle_a, self.cie], "meeting.record,1",
            event_date=JOUR, once_per_key=self.cle_a)
        seconde = campagne._bf_pulse_invite(
            personne, [self.cle_a, self.cie], "meeting.record,2",
            event_date=JOUR, once_per_key=self.cle_a)
        autre_org = campagne._bf_pulse_invite(
            personne, [self.cle_b, self.cie], "meeting.record,3",
            event_date=JOUR, once_per_key=self.cle_b)
        self.assertTrue(premiere)
        self.assertFalse(seconde)
        self.assertTrue(autre_org)

    def test_un_evenement_n_invite_pas_deux_fois_d_une_campagne_a_l_autre(self):
        ancienne = self._continue(name="Ancienne", source_key="essai")
        self._inviter(ancienne, self.employees[0], [self.cie], "meeting.record,7")
        ancienne.action_close()
        nouvelle = self._continue(name="Nouvelle", source_key="essai")
        self.assertFalse(self._inviter(nouvelle, self.employees[0], [self.cie],
                                       "meeting.record,7"))

    def _commentaires(self, campagne, textes):
        for employe, texte in zip(self.employees, textes, strict=False):
            invitation = self._inviter(campagne, employe, [self.cie], "meeting.record,1")
            self._repondre_continu(invitation, self.choix_oui, texte=texte)

    def test_les_commentaires_restent_dans_leur_campagne(self):
        """`company-<id>` est aussi la clé d'une vague « toute l'entreprise »."""
        # Même axe que la question ouverte des vagues : sinon l'axe seul les
        # séparait et l'essai ne prouvait rien.
        self.question_commentaire.metric_id = self.question_text.metric_id
        campagne = self._continue()
        self._commentaires(campagne, ["Commentaire de rencontre %s" % i for i in range(6)])
        self._publier(campagne)
        vague = self._campaign(name="Vague voisine")
        vague.action_open()
        vague.date_open = date(2026, 11, 20)
        for invitation in vague.invitation_ids[:6]:
            self._repondre(invitation, note=7, texte="Commentaire de vague %s" % invitation.id)
        vague.action_close()
        score_vague = self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", vague.id), ("verbatims_displayable", "=", True)], limit=1)
        self.assertTrue(score_vague, "la vague d'essai doit publier ses commentaires")
        self.assertNotIn("Commentaire de rencontre", score_vague.verbatim_html)

    def test_les_commentaires_sont_tries_par_leur_texte(self):
        """L'ordre de versement dirait qui est arrivé seul dans le dernier lot."""
        campagne = self._continue()
        self._commentaires(campagne, ["zèbre", "Abricot", "mangue", "Banane", "cerise"])
        ligne = self._score(self._publier(campagne), self.cie)
        html = str(ligne.verbatim_html)
        positions = [html.index(t) for t in ("Abricot", "Banane", "cerise", "mangue", "zèbre")]
        self.assertEqual(positions, sorted(positions))

    def test_le_nombre_de_commentaires_se_tait_sous_le_seuil(self):
        campagne = self._continue()
        self._commentaires(campagne, ["Un seul mot", None, None, None, None])
        ligne = self._score(self._publier(campagne), self.cie)
        self.assertTrue(ligne.is_displayable)
        self.assertEqual(ligne.verbatim_count, 0)
        self.assertFalse(ligne.verbatims_displayable)
        self.assertFalse(ligne.verbatim_html)

    # 7. Registres fermés et cas limites -------------------------------

    def test_un_evenement_d_avant_l_ouverture_n_invite_pas(self):
        """Aucune publication ne lirait jamais ses réponses."""
        campagne = self._continue()
        self.assertFalse(self._inviter(campagne, self.employees[0], [self.cie],
                                       "meeting.record,1", jour=date(2026, 10, 20)))

    def test_le_plafond_couvre_sept_jours_et_non_la_journee(self):
        campagne = self._continue(weekly_cap=2)
        personne = self.employees[0]
        for n in range(2):
            self._inviter(campagne, personne, [self.cie], "meeting.record,%s" % n)
        self.assertFalse(self._inviter(campagne, personne, [self.cie], "meeting.record,8",
                                       jour=JOUR + timedelta(days=3)))

    def test_retour_au_brouillon_refuse(self):
        """Revenue au brouillon, la campagne échappait au gel."""
        campagne = self._continue()
        par_rh = campagne.with_user(self.rh)
        for vals in ({"state": "draft"}, {"state": "closed"}, {"date_close": JOUR}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                par_rh.write(vals)
        self.assertEqual(campagne.state, "open")

    def test_les_seuils_d_une_campagne_ouverte_sont_figes(self):
        campagne = self._continue()
        for vals in ({"score_threshold": 6}, {"text_threshold": 6}):
            with self.subTest(vals=vals), self.assertRaises(UserError):
                campagne.with_user(self.rh).write(vals)

    def test_rh_ferme_par_le_bouton(self):
        campagne = self._continue()
        self.rh.sudo().email = "rh.essai@exemple.test"  # le message de fermeture est signé
        with self._aujourdhui(date(2026, 11, 20)):
            campagne.with_user(self.rh).action_close()
        self.assertEqual(campagne.state, "closed")

    def test_une_vague_ouverte_ne_devient_pas_continue(self):
        vague = self._campaign()
        vague.action_open()
        with self.assertRaises(UserError):
            vague.with_user(self.rh).mode = "continuous"

    def test_effacer_un_choix_n_efface_pas_le_sas(self):
        from psycopg2 import IntegrityError
        from odoo.tools import mute_logger
        campagne = self._continue()
        invitation = self._inviter(campagne, self.employees[0], [self.cie], "meeting.record,1")
        self._repondre_continu(invitation, self.choix_courriel)
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError), \
                self.env.cr.savepoint():
            self.choix_courriel.unlink()
        self.assertTrue(self.env["bf.ex.pulse.staging"].sudo().search([
            ("campaign_id", "=", campagne.id)]))

    def test_le_registre_du_continu_reste_ferme_a_rh(self):
        """RH voyait qui avait répondu à combien d'invitations."""
        campagne = self._continue()
        invitation = self._inviter(campagne, self.employees[0], [self.cie], "meeting.record,1")
        self._repondre_continu(invitation, self.choix_oui)
        self.env.invalidate_all()
        self.assertFalse(self.env["bf.ex.pulse.invitation"].with_user(self.rh).search([
            ("campaign_id", "=", campagne.id)]))
        par_rh = campagne.with_user(self.rh)
        self.assertEqual((par_rh.invitation_count, par_rh.response_count), (1, 1))

    # 8. Bornes des contrôles -------------------------------------------

    def test_une_campagne_fermee_n_invite_plus(self):
        """Décembre n'est pas publié : seul l'état ferme la porte."""
        campagne = self._continue()
        with self._aujourdhui(date(2026, 11, 20)):
            campagne.action_close()
        self.assertFalse(self._inviter(campagne, self.employees[0], [self.cie],
                                       "meeting.record,1", jour=date(2026, 12, 5)))

    def test_un_employe_d_une_autre_societe_n_est_pas_invite(self):
        campagne = self._continue()
        autre = self.env["res.company"].create({"name": "Autre société d'essai"})
        etranger = self.env["hr.employee"].create({
            "name": "Personne d'ailleurs", "company_id": autre.id,
            "work_email": "ailleurs@exemple.test"})
        self.assertFalse(self._inviter(campagne, etranger, [self.cie], "meeting.record,1"))

    def test_le_continu_n_envoie_pas_de_liens_a_la_main(self):
        campagne = self._continue()
        with self.assertRaises(UserError):
            campagne.action_send_invitations()

    def test_une_question_a_un_seul_choix_bloque_l_ouverture(self):
        question = self.env["bf.ex.pulse.question"].create({
            "title": "Un seul choix", "metric_id": self.metric_format.id,
            "question_kind": "choice",
            "choice_ids": [(0, 0, {"label": "Seul", "value": 5})],
        })
        campagne = self._campaign(name="Choix incomplets", mode="continuous",
                                  question_ids=[(6, 0, [question.id])])
        with self.assertRaises(UserError):
            campagne.action_open()

    def _cinq_reponses(self, campagne, cles=None, choix=None):
        for employe in self.employees[:5]:
            invitation = self._inviter(campagne, employe, cles or [self.cie], "meeting.record,1")
            self._repondre_continu(invitation, choix or self.choix_oui)

    def test_la_fermeture_publie_la_periode_en_cours(self):
        campagne = self._continue()
        self._cinq_reponses(campagne)
        with self._aujourdhui(date(2026, 11, 20)):
            campagne.action_close()
        self.assertEqual(campagne.published_until, date(2026, 11, 30))
        self.assertTrue(self._score(self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id)]), self.cie).is_displayable)

    def test_une_vague_n_efface_pas_les_scores_du_continu(self):
        """Même société, même `period_end` : le ménage de la fenêtre les visait."""
        campagne = self._continue()
        self._cinq_reponses(campagne)
        avant = self._publier(campagne)
        self.assertTrue(avant)
        self.assertEqual(set(avant.mapped("period_start")), {date(2026, 11, 1)})
        # 30 jours finissant le 30 novembre : la fenêtre de la vague a alors
        # exactement la société, le début et la fin des scores du continu.
        vague = self._campaign(name="Vague du 30 novembre", window_days=30)
        vague.action_open()
        vague.date_open = date(2026, 11, 30)
        self.env["bf.ex.pulse.score"]._rebuild_for_campaign(vague)
        self.assertEqual(avant.exists(), avant)

    def test_un_parent_masque_emporte_ses_enfants(self):
        """A (6) masqué par complément (B n'a que 3 personnes) : sa série de 5,
        restée visible, se lirait par la société moins elle."""
        campagne = self._continue()
        groupes = ([["series-a1", self.cle_a, self.cie]] * 5 + [[self.cle_a, self.cie]]
                   + [[self.cle_b, self.cie]] * 3)
        for employe, cles in zip(self.employees, groupes, strict=False):
            invitation = self._inviter(campagne, employe, cles, "meeting.record,1")
            self._repondre_continu(invitation, self.choix_oui)
        scores = self._publier(campagne)
        self.assertTrue(self._score(scores, self.cie).is_displayable)
        self.assertFalse(self._score(scores, self.cle_a).is_displayable)
        self.assertFalse(self._score(scores, "series-a1").is_displayable)

    def test_les_commentaires_d_une_autre_campagne_continue_restent_chez_elle(self):
        ancienne = self._continue(name="Ancienne", source_key="essai-a")
        self._commentaires(ancienne, ["Ancien commentaire %s" % i for i in range(5)])
        self._publier(ancienne)
        nouvelle = self._continue(name="Nouvelle", source_key="essai-b")
        self._commentaires(nouvelle, ["Nouveau commentaire %s" % i for i in range(5)])
        ligne = self._score(self._publier(nouvelle), self.cie)
        self.assertTrue(ligne.verbatims_displayable)
        self.assertIn("Nouveau commentaire", ligne.verbatim_html)
        self.assertNotIn("Ancien commentaire", ligne.verbatim_html)

    def test_les_invites_sans_reponse_ne_comptent_pas(self):
        campagne = self._continue()
        for employe in self.employees[5:7]:
            self._inviter(campagne, employe, [self.cie], "meeting.record,1")
        self._cinq_reponses(campagne)
        self.assertEqual(self._score(self._publier(campagne), self.cie).respondent_count, 5)

    def test_un_invite_sans_reponse_ne_protege_pas_un_voisin(self):
        """B : 3 réponses et 2 invités muets. Comptés, les muets porteraient B
        au seuil, le reste de la société deviendrait nul et A se publierait :
        la société moins A donnerait alors la moyenne des trois de B."""
        campagne = self._continue()
        for employe in self.employees[:5]:
            invitation = self._inviter(campagne, employe, [self.cle_a, self.cie], "meeting.record,1")
            self._repondre_continu(invitation, self.choix_oui)
        for employe in self.employees[5:8]:
            invitation = self._inviter(campagne, employe, [self.cle_b, self.cie], "meeting.record,2")
            self._repondre_continu(invitation, self.choix_courriel)
        for employe in self.employees[8:10]:
            self._inviter(campagne, employe, [self.cle_b, self.cie], "meeting.record,2")
        scores = self._publier(campagne)
        self.assertTrue(self._score(scores, self.cie).is_displayable)
        self.assertFalse(self._score(scores, self.cle_a).is_displayable)
        self.assertFalse(self._score(scores, self.cle_b).is_displayable)

    def test_le_menu_des_scores_reste_a_rh(self):
        """Le personnel lit maintenant ses scores : le menu, lui, reste à RH."""
        menu = self.env.ref("bf_employee_experience_pulse.menu_pulse_score")
        employe = self.env["res.users"].create({
            "name": "Personnel d'essai", "login": "pulse-personnel-menu",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        # Sans le groupe, rien d'autre ne cacherait ce menu : le personnel lit
        # le modèle (ses segments), et Odoo ne retire que les menus illisibles.
        self.assertTrue(self.env["bf.ex.pulse.score"].with_user(employe).has_access("read"))
        self.assertEqual(menu.groups_id, self.env.ref("hr.group_hr_user"))
        Menu = self.env["ir.ui.menu"]
        self.assertNotIn(menu.id, Menu.with_user(employe)._visible_menu_ids())
        self.assertIn(menu.id, Menu.with_user(self.rh)._visible_menu_ids())

