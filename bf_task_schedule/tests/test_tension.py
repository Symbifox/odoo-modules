# -*- coding: utf-8 -*-
"""Essais du relevé de tension, le palier qui ne coûte aucun champ.

91 arêtes des deux bases demandent de finir avant leur prédécesseur, et 1 221
sous-tâches sont dues après leur parent. Ces essais éprouvent que le module les
nomme, et qu'il refuse d'inventer un chemin critique qu'il ne peut pas calculer.
"""
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestTension(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.societe = cls.env["res.company"].create({"name": "Tension : société"})
        cls.env.user.company_ids = [(4, cls.societe.id)]
        cls.env = cls.env(context=dict(cls.env.context,
                                       allowed_company_ids=[cls.societe.id]))
        cls.projet = cls.env["project.project"].with_company(cls.societe).create({
            "name": "Tension : projet", "company_id": cls.societe.id})

    def _tache(self, nom, echeance=None, **kw):
        valeurs = {"name": nom, "project_id": self.projet.id,
                   "company_id": self.societe.id}
        if echeance:
            valeurs["date_deadline"] = echeance
        if "time_of_day_id" in self.env["project.task"]._fields:
            # `bf_time_of_day` (BF) donne à une tâche neuve le créneau le plus
            # proche de l'HEURE COURANTE et recale l'heure de son échéance : la
            # suite de la 1.0.1 rendait 13 échecs à 4 h 27, verte à 2 h. Créneau
            # vide, pour que l'essai ne dépende pas de l'heure où il tourne.
            valeurs["time_of_day_id"] = False
        valeurs.update(kw)
        return self.env["project.task"].with_company(self.societe).create(valeurs)

    def test_une_arete_a_l_envers_est_impossible(self):
        amont = self._tache("Amont", "2026-10-09 20:00:00")
        aval = self._tache("Aval", "2026-08-19 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertEqual(aval.bf_schedule_tension, "conflict")
        self.assertEqual(aval.bf_schedule_slack, -51)
        self.assertIn("bloque", aval.bf_schedule_tension_label)
        self.assertEqual(aval.bf_schedule_tension_source_id, amont)

    def test_le_meme_jour_est_sans_marge(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-21 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertEqual(aval.bf_schedule_tension, "tight")
        self.assertEqual(aval.bf_schedule_slack, 0)

    def test_une_marge_positive_est_coherente(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-28 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertEqual(aval.bf_schedule_tension, "ok")
        self.assertEqual(aval.bf_schedule_slack, 7)

    def test_sans_echeance_rien_n_est_mesurable(self):
        amont = self._tache("Amont")
        aval = self._tache("Aval", "2026-09-28 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertEqual(aval.bf_schedule_tension, "none")

    def test_une_sous_tache_qui_depasse_son_parent(self):
        parent = self._tache("Parent", "2026-09-21 20:00:00")
        enfant = self._tache("Enfant", "2026-09-28 20:00:00", parent_id=parent.id)
        self.assertEqual(enfant.bf_schedule_tension, "conflict")
        self.assertIn("parente", enfant.bf_schedule_tension_label)

    def test_la_tension_se_recalcule_quand_l_amont_bouge(self):
        """Le champ est stocké : il doit suivre le déplacement du prédécesseur."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-28 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertEqual(aval.bf_schedule_tension, "ok")
        amont.date_deadline = "2026-10-15 20:00:00"
        self.assertEqual(aval.bf_schedule_tension, "conflict")

    def test_le_releve_nomme_les_impossibles(self):
        amont = self._tache("Amont du relevé", "2026-10-09 20:00:00")
        aval = self._tache("Aval du relevé", "2026-08-19 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        releve = self.env["bf.task.schedule.tension"].create(
            {"project_id": self.projet.id})
        html = releve.report_html
        self.assertIn("Arêtes impossibles", html)
        self.assertIn("Aval du relevé", html)

    def test_le_releve_refuse_d_inventer_un_chemin_critique(self):
        """🔴 22 débuts planifiés sur 8 314 tâches : le relevé doit le DIRE."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-28 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        releve = self.env["bf.task.schedule.tension"].create(
            {"project_id": self.projet.id})
        html = releve.report_html
        self.assertIn("Chemin critique", html)
        self.assertIn("pas calculable", html)

    def test_le_releve_compte_les_racines(self):
        racine = self._tache("Racine", "2026-09-21 20:00:00")
        milieu = self._tache("Milieu", "2026-09-22 20:00:00")
        milieu.depend_on_ids = [(4, racine.id)]
        fin = self._tache("Fin", "2026-09-23 20:00:00")
        fin.depend_on_ids = [(4, milieu.id)]
        releve = self.env["bf.task.schedule.tension"].create(
            {"project_id": self.projet.id})
        self.assertIn("1 racine(s)", releve.report_html)

    def test_l_assistant_montre_avant_d_ecrire(self):
        """L'aperçu ne doit RIEN laisser derrière lui, ni date ni règle."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval")
        aval.depend_on_ids = [(4, amont.id)]
        assistant = self.env["bf.task.schedule.wizard"].create(
            {"project_id": self.projet.id})
        assistant.action_preview()
        self.assertTrue(assistant.line_ids)
        self.assertEqual(aval.bf_schedule_mode, "manual",
                         "l'aperçu a armé la tâche et ne l'a pas défait")
        self.assertFalse(aval.date_deadline)
        assistant.action_apply()
        self.assertEqual(aval.bf_schedule_mode, "computed")
        self.assertTrue(aval.date_deadline)

    # ------------------------------------------------------------- sécurité
    def test_le_releve_echappe_les_noms_de_taches(self):
        """🔴 Éprouvé au banc : le relevé est un Html `sanitize=False` et il
        concaténait les noms bruts. Une tâche renommée suffisait à faire exécuter
        du script dans le navigateur de qui ouvre le relevé du projet."""
        mechant = '<img src=x onerror="alert(1)">'
        amont = self._tache(mechant, "2026-10-09 20:00:00")
        aval = self._tache("Aval", "2026-08-19 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        releve = self.env["bf.task.schedule.tension"].create(
            {"project_id": self.projet.id})
        html = releve.report_html or ""
        self.assertNotIn(mechant, html, "le nom brut ne doit jamais entrer tel quel")
        self.assertIn("&lt;img", html, "il doit y entrer échappé")

    def test_le_message_de_synthese_echappe_les_noms(self):
        """Le corps posé au chatter vient des mêmes noms saisis."""
        # ⚠️ Le message ne liste QUE les tâches déplacées : c'est donc la
        # tâche CALCULÉE qui doit porter le nom piégé, pas son prédécesseur.
        mechant = '<b onmouseover="alert(1)">Aval</b>'
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache(mechant, bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        message = self.env["mail.message"].search(
            [("model", "=", "project.project"), ("res_id", "=", self.projet.id)],
            order="id desc", limit=1)
        self.assertTrue(message)
        # ⚠️ Le texte « onmouseover » RESTE lisible dans le corps, et c'est
        # normal : il y est comme texte, pas comme attribut. Ce qui se contrôle,
        # c'est qu'aucune BALISE venue du nom n'a survécu.
        self.assertNotIn('<b onmouseover', message.body,
                         "la balise saisie ne doit pas survivre")
        self.assertIn("&lt;b", message.body, "le nom saisi doit être échappé")
        self.assertIn("<li>", message.body,
                      "mais le corps du message doit rester du vrai HTML : "
                      "message_post échappe un str, il faut un Markup")

    def test_l_etiquette_ne_recopie_pas_le_nom_du_voisin(self):
        """🔴 Une étiquette est un texte : elle se lit sans repasser par les
        droits. Elle rendait donc visible le nom d'une tâche que la personne n'a
        peut-être pas le droit de lire. Le lien, lui, est contrôlé à l'affichage."""
        amont = self._tache("Nom qui ne doit pas fuir", "2026-10-09 20:00:00")
        aval = self._tache("Aval", "2026-08-19 20:00:00")
        aval.depend_on_ids = [(4, amont.id)]
        self.assertNotIn("Nom qui ne doit pas fuir", aval.bf_schedule_tension_label)
        self.assertEqual(aval.bf_schedule_tension_source_id, amont)

    def test_les_methodes_qui_ecrivent_sont_privees(self):
        """Une méthode publique est appelable en XML-RPC par tout interne."""
        Tache = self.env["project.task"]
        self.assertFalse(hasattr(Tache, "bf_schedule_appliquer"))
        self.assertFalse(hasattr(Tache, "bf_schedule_simuler"))
        self.assertTrue(hasattr(Tache, "_bf_schedule_appliquer"))
