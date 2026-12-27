# -*- coding: utf-8 -*-
"""Essais de la propagation, contre la vraie base.

Les faits éprouvés ici viennent des mesures du 2026-09-21 : un gabarit cloné qui
porte son réseau et aucune date, une chaîne de tâches dont la tête glisse, une
sous-tâche due après son parent, et 8 909 messages de suivi qu'une propagation
ne doit pas multiplier.
"""
from datetime import datetime

import pytz

from odoo import fields
from odoo.tests import TransactionCase, tagged

TORONTO = pytz.timezone("America/Toronto")


@tagged("post_install", "-at_install")
class TestPropagation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendrier = cls.env["resource.calendar"].create({
            "name": "Planification : semaine de Montréal",
            "tz": "America/Toronto",
        })
        cls.societe = cls.env["res.company"].create({
            "name": "Planification : société d'essai",
            "resource_calendar_id": cls.calendrier.id,
        })
        cls.env.user.company_ids = [(4, cls.societe.id)]
        cls.env = cls.env(context=dict(cls.env.context,
                                       allowed_company_ids=[cls.societe.id]))
        cls.projet = cls.env["project.project"].with_company(cls.societe).create({
            "name": "Planification : projet d'essai",
            "company_id": cls.societe.id,
        })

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

    def _sans_creneau(self):
        """Voir `_tache` : pas de créneau `bf_time_of_day`, pas d'heure recalée."""
        if "time_of_day_id" in self.env["project.task"]._fields:
            return {"time_of_day_id": False}
        return {}

    def _locale(self, tache):
        return pytz.utc.localize(tache.date_deadline).astimezone(TORONTO)

    # ------------------------------------------------------------- le défaut
    def test_une_tache_neuve_est_manuelle(self):
        """🔴 Le défaut décide de tout : 2 010 arêtes ne doivent pas se redater
        toutes seules le jour de l'installation."""
        tache = self._tache("Neuve")
        self.assertEqual(tache.bf_schedule_mode, "manual")

    def test_une_tache_manuelle_ne_bouge_pas(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-01 20:00:00",
                           depend_on_ids=[(6, 0, [])])
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-01 20:00:00")

    # ----------------------------------------------------------- le calcul
    def test_un_successeur_calcule_suit_son_predecesseur(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")       # lundi 16 h
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_origin="predecessor_end",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-22 20:00:00")
        self.assertEqual(aval.bf_schedule_source_id, amont)
        self.assertTrue(aval.bf_schedule_computed_on)

    def test_l_heure_de_la_journee_est_conservee(self):
        amont = self._tache("Amont", "2026-09-18 13:30:00")       # 9 h 30 locale
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(self._locale(aval).hour, 9)
        self.assertEqual(self._locale(aval).minute, 30)

    def test_la_chaine_entiere_se_date_en_une_passe(self):
        """Le cas mesuré sur une base réelle : une racine, tout le reste suit."""
        racine = self._tache("1. Racine", "2026-09-21 20:00:00")
        precedent = racine
        suite = []
        for rang in range(2, 7):
            tache = self._tache("%d. Suite" % rang, bf_schedule_mode="computed",
                                bf_schedule_offset=1, bf_schedule_unit="work_days")
            tache.depend_on_ids = [(4, precedent.id)]
            suite.append(tache)
            precedent = tache
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        attendues = ["2026-09-22 20:00:00", "2026-09-23 20:00:00",
                     "2026-09-24 20:00:00", "2026-09-25 20:00:00",
                     "2026-09-28 20:00:00"]
        self.assertEqual([fields.Datetime.to_string(t.date_deadline) for t in suite],
                         attendues)

    def test_le_parent_remonte_ses_enfants(self):
        """🔴 994 sous-tâches chez BF sont dues après leur parent. Ici, plus."""
        parent = self._tache("Parent", "2026-09-01 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_origin="children_end",
                             bf_schedule_offset=0, bf_schedule_unit="days")
        self._tache("Enfant tôt", "2026-09-10 20:00:00", parent_id=parent.id)
        tard = self._tache("Enfant tard", "2026-09-30 20:00:00", parent_id=parent.id)
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(parent.date_deadline, tard.date_deadline)

    def test_le_parent_attend_que_ses_enfants_soient_calcules(self):
        """🔴 Éprouvé par mutation : le premier essai du parent passait même sans
        arête enfant vers parent, parce que ses enfants portaient des dates
        FIXES. Il ne prouvait donc pas l'ordre. Ici l'enfant est lui-même calculé
        depuis un prédécesseur : si le parent passe avant lui, il remonte la date
        d'hier."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        parent = self._tache("Parent", "2026-09-02 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_origin="children_end",
                             bf_schedule_offset=0, bf_schedule_unit="days")
        enfant = self._tache("Enfant calculé", "2026-09-01 20:00:00",
                             parent_id=parent.id,
                             bf_schedule_mode="computed",
                             bf_schedule_origin="predecessor_end",
                             bf_schedule_offset=3, bf_schedule_unit="work_days")
        enfant.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(enfant.date_deadline),
                         "2026-09-24 20:00:00")
        self.assertEqual(parent.date_deadline, enfant.date_deadline,
                         "le parent doit voir la date NEUVE de son enfant")

    def test_le_jalon_et_le_debut_de_projet_servent_d_ancre(self):
        jalon = self.env["project.milestone"].create({
            "name": "Planification : jalon", "project_id": self.projet.id,
            "deadline": "2026-10-15"})
        tache = self._tache("Depuis le jalon", bf_schedule_mode="computed",
                            bf_schedule_origin="milestone", bf_schedule_offset=-2,
                            bf_schedule_unit="work_days", milestone_id=jalon.id)
        self.projet.bf_schedule_anchor = "2026-09-21 20:00:00"
        ancree = self._tache("Depuis l'ancrage", bf_schedule_mode="computed",
                             bf_schedule_origin="project_start",
                             bf_schedule_offset=3, bf_schedule_unit="days")
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(self._locale(tache).date(), datetime(2026, 10, 13).date())
        self.assertEqual(fields.Datetime.to_string(ancree.date_deadline),
                         "2026-09-24 20:00:00")

    # ------------------------------------------------------------- les refus
    def test_une_regle_sans_base_dit_son_motif_et_n_ecrit_rien(self):
        amont = self._tache("Amont sans date")
        aval = self._tache("Aval", "2026-09-21 20:00:00",
                           bf_schedule_mode="computed", bf_schedule_offset=1)
        aval.depend_on_ids = [(4, amont.id)]
        changements = self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        motifs = [c["reason"] for c in changements if c["reason"]]
        self.assertTrue(any("prédécesseur" in m for m in motifs))
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-21 20:00:00")

    def test_une_simulation_n_ecrit_rien(self):
        """🔴 Le premier jet posait les valeurs sur les enregistrements : hors
        onchange, `tache.date_deadline = x` écrit en base, avec son suivi."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        changements = self.projet._bf_schedule_taches()._bf_schedule_simuler()
        self.assertEqual(len(changements), 1)
        self.assertFalse(aval.date_deadline)

    # ------------------------------------------------------------- le bruit
    def test_la_propagation_n_ecrit_pas_de_suivi_sur_la_tache(self):
        """🔴 8 909 déplacements d'échéance en un an = 8 909 messages. Une passe
        qui redate mille tâches n'a pas le droit d'en écrire mille de plus."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        def compter():
            # 🔴 Le suivi d'Odoo s'écrit au PRÉ-COMMIT, jamais à l'écriture. Sans
            # ce `precommit.run()`, un essai qui compte les messages du chatter
            # rend le même vert que le suivi soit actif ou coupé : il n'éprouve
            # rien. Mesuré au banc le 2026-09-21, sonde à l'appui.
            self.env.flush_all()
            self.env.cr.precommit.run()
            messages = self.env["mail.message"].search_count([
                ("model", "=", "project.task"), ("res_id", "=", aval.id)])
            suivis = self.env["mail.tracking.value"].search_count([
                ("mail_message_id.model", "=", "project.task"),
                ("mail_message_id.res_id", "=", aval.id)])
            projet = self.env["mail.message"].search_count([
                ("model", "=", "project.project"), ("res_id", "=", self.projet.id)])
            return messages, suivis, projet

        avant = compter()
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        apres = compter()
        self.assertEqual(apres[0], avant[0], "aucun message sur la tâche")
        self.assertEqual(apres[1], avant[1], "aucune valeur de suivi sur la tâche")
        self.assertEqual(apres[2], avant[2] + 1,
                         "un seul message de synthèse sur le projet")

    # ----------------------------------------------------------- l'armement
    def test_sans_armement_un_deplacement_n_entraine_rien(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", "2026-09-22 20:00:00",
                           bf_schedule_mode="computed", bf_schedule_offset=1,
                           bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        amont.date_deadline = "2026-09-28 20:00:00"
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-22 20:00:00")

    def test_arme_un_deplacement_entraine_le_reseau(self):
        self.projet.bf_schedule_auto = True
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        amont.date_deadline = "2026-09-28 20:00:00"
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-29 20:00:00")

    def test_le_cron_ne_touche_que_les_projets_armes(self):
        autre = self.env["project.project"].with_company(self.societe).create({
            "name": "Planification : projet désarmé", "company_id": self.societe.id})
        amont = self.env["project.task"].create({**self._sans_creneau(),
            "name": "Amont", "project_id": autre.id,
            "date_deadline": "2026-09-21 20:00:00"})
        aval = self.env["project.task"].create({**self._sans_creneau(),
            "name": "Aval", "project_id": autre.id,
            "bf_schedule_mode": "computed", "bf_schedule_offset": 1,
            "bf_schedule_unit": "work_days", "depend_on_ids": [(4, amont.id)]})
        self.env["project.project"]._bf_schedule_cron()
        self.assertFalse(aval.date_deadline)
        autre.bf_schedule_auto = True
        self.env["project.project"]._bf_schedule_cron()
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-22 20:00:00")

    # ------------------------------------------------------------- le clone
    def test_un_clone_de_gabarit_garde_ses_regles(self):
        """Le cas d'un gabarit réel : 59 tâches liées, aucune date, un clone par
        mandat. La règle doit voyager avec la copie."""
        racine = self._tache("Racine du gabarit")
        suivante = self._tache("Suite du gabarit", bf_schedule_mode="computed",
                               bf_schedule_offset=2, bf_schedule_unit="work_days")
        suivante.depend_on_ids = [(4, racine.id)]
        copie = self.projet.copy({"name": "Mandat cloné"})
        clonees = copie.task_ids.filtered(lambda t: t.bf_schedule_mode == "computed")
        self.assertTrue(clonees, "la règle doit survivre à la copie")
        self.assertEqual(clonees[0].bf_schedule_offset, 2)
        self.assertFalse(clonees[0].bf_schedule_source_id,
                         "la source se calcule à la lecture (1.0.2) : la copie "
                         "n'a aucun prédécesseur daté, donc aucune source")

    def test_le_fuseau_vient_du_calendrier_de_la_societe(self):
        """🔴 Pas celui de la personne connectée.

        L'une lit Odoo depuis Auckland, l'autre depuis Montréal. Une règle
        « un jour ouvrable » calculée dans le fuseau du LECTEUR poserait deux
        dates différentes pour la même tâche selon qui appuie sur le bouton. Ici
        on met la personne à Auckland et la société à Montréal : c'est la société
        qui doit gagner.
        """
        self.env.user.tz = "Pacific/Auckland"
        # Vendredi 22 h à Montréal, samedi 15 h à Auckland.
        amont = self._tache("Amont", "2026-03-14 02:00:00")
        aval = self._tache("Aval", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="work_days")
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        # Montréal : vendredi + 1 jour ouvrable = lundi 16, à 22 h locale.
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-03-17 02:00:00")

    def test_sans_calendrier_le_repli_est_montreal(self):
        sans = self.env["res.company"].create({"name": "Planification : sans calendrier"})
        sans.resource_calendar_id = False
        self.env.user.company_ids = [(4, sans.id)]
        projet = self.env["project.project"].with_company(sans).create({
            "name": "Sans calendrier", "company_id": sans.id})
        amont = self.env["project.task"].create({**self._sans_creneau(),
            "name": "Amont", "project_id": projet.id, "company_id": sans.id,
            "date_deadline": "2026-09-18 20:00:00"})
        aval = self.env["project.task"].create({**self._sans_creneau(),
            "name": "Aval", "project_id": projet.id, "company_id": sans.id,
            "bf_schedule_mode": "computed", "bf_schedule_offset": 1,
            "bf_schedule_unit": "work_days", "depend_on_ids": [(4, amont.id)]})
        projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline),
                         "2026-09-21 20:00:00")

    def test_un_gabarit_sans_aucune_date_se_date_depuis_l_ancrage(self):
        """🔴 Le cas qui a fait rater la première version de l'assistant.

        Mesuré sur une base réelle le 2026-09-21 : un projet gabarit porte
        76 tâches, 74 liées et ZÉRO échéance. Sans dater
        les racines depuis l'ancrage, la passe ne trouve aucun prédécesseur daté
        et ne bouge rien du tout : l'assistant rendait un aperçu vide sur
        exactement le projet qu'il devait servir.
        """
        gabarit = self.env["project.project"].with_company(self.societe).create({
            "name": "Gabarit sans dates", "company_id": self.societe.id})
        taches = []
        precedente = None
        for rang in range(6):
            tache = self.env["project.task"].with_company(self.societe).create({**self._sans_creneau(),
                "name": "Étape %d" % rang, "project_id": gabarit.id,
                "company_id": self.societe.id})
            if precedente:
                tache.depend_on_ids = [(4, precedente.id)]
            taches.append(tache)
            precedente = tache
        self.assertFalse(any(t.date_deadline for t in taches))
        assistant = self.env["bf.task.schedule.wizard"].create({
            "project_id": gabarit.id, "anchor": "2026-09-21 20:00:00"})
        assistant.action_preview()
        self.assertEqual(len(assistant.line_ids), 6,
                         "les six étapes doivent apparaître à l'aperçu")
        assistant.action_apply()
        self.assertTrue(all(t.date_deadline for t in taches),
                        "une seule date d'ancrage doit dater toute la chaîne")
        self.assertEqual(fields.Datetime.to_string(taches[0].date_deadline),
                         "2026-09-21 20:00:00")
        self.assertEqual(fields.Datetime.to_string(taches[-1].date_deadline),
                         "2026-09-28 20:00:00")

    def test_sans_l_option_des_racines_le_gabarit_ne_bouge_pas(self):
        """L'option existe parce qu'elle change tout : la preuve par son absence."""
        gabarit = self.env["project.project"].with_company(self.societe).create({
            "name": "Gabarit témoin", "company_id": self.societe.id})
        a = self.env["project.task"].with_company(self.societe).create({**self._sans_creneau(),
            "name": "A", "project_id": gabarit.id, "company_id": self.societe.id})
        b = self.env["project.task"].with_company(self.societe).create({**self._sans_creneau(),
            "name": "B", "project_id": gabarit.id, "company_id": self.societe.id,
            "depend_on_ids": [(4, a.id)]})
        assistant = self.env["bf.task.schedule.wizard"].create({
            "project_id": gabarit.id, "anchor": "2026-09-21 20:00:00",
            "arm_roots": False})
        assistant.action_preview()
        assistant.action_apply()
        self.assertFalse(a.date_deadline)
        self.assertFalse(b.date_deadline)


    # ------------------------------------------------- le plancher (1.0.4)
    def test_une_date_qui_ne_depend_pas_de_nous_ne_recule_pas(self):
        """🔴 Le défaut trouvé en armant un VRAI projet, le 2026-09-21.

        Le réseau des finances de Blue Fox avançait « Produire T2 », « CO-17 » et
        l'assemblée annuelle du 30 novembre au 24 septembre, parce que leurs
        prédécesseurs étaient fermés. Une déclaration fiscale ne remonte pas
        parce qu'on a fini tôt : c'est la contrainte « au plus tôt le » de
        Microsoft Project.
        """
        amont = self._tache("Amont fini tôt", "2026-09-21 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="work_days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        changements = self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2026-11-30 20:00:00", "la date légale ne bouge pas")
        motifs = [c["reason"] for c in changements if c["task"] == legale]
        self.assertTrue(motifs and "plancher" in motifs[0],
                        "et le refus se dit, au lieu de passer sous silence")

    def test_le_plancher_laisse_quand_meme_repousser(self):
        """Le plancher n'est pas un verrou : un retard doit toujours passer."""
        amont = self._tache("Amont en retard", "2026-12-15 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="work_days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2026-12-16 20:00:00",
                         "repousser reste permis, c'est avancer qui ne l'est pas")

    def test_sans_le_plancher_la_date_legale_recule(self):
        """TÉMOIN : le comportement mesuré en prod, sans la case."""
        amont = self._tache("Amont fini tôt", "2026-09-21 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="work_days",
                             bf_schedule_never_earlier=False)
        legale.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2026-09-22 20:00:00")

    def test_le_plancher_date_une_tache_qui_n_a_pas_encore_d_echeance(self):
        """Sans échéance, il n'y a pas de plancher : la règle pose la date."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        neuve = self._tache("Sans date", bf_schedule_mode="computed",
                            bf_schedule_offset=1, bf_schedule_unit="work_days",
                            bf_schedule_never_earlier=True)
        neuve.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(neuve.date_deadline),
                         "2026-09-22 20:00:00")

    def test_le_plancher_tient_aussi_le_successeur(self):
        """Le successeur d'une date tenue part de la date TENUE, pas de celle
        que la règle voulait poser."""
        amont = self._tache("Amont fini tôt", "2026-09-21 20:00:00")
        legale = self._tache("Assemblée annuelle", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="work_days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        suite = self._tache("Procès-verbal", bf_schedule_mode="computed",
                            bf_schedule_offset=2, bf_schedule_unit="days")
        suite.depend_on_ids = [(4, legale.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(suite.date_deadline),
                         "2026-12-02 20:00:00")

    def test_le_plancher_se_lit_dans_la_regle(self):
        tache = self._tache("Lisible", "2026-11-30 20:00:00", bf_schedule_mode="computed",
                            bf_schedule_offset=1, bf_schedule_unit="work_days",
                            bf_schedule_never_earlier=True)
        self.assertIn("sans jamais l'avancer", tache.bf_schedule_explanation)
        tache.bf_schedule_never_earlier = False
        self.assertNotIn("sans jamais l'avancer", tache.bf_schedule_explanation)

    def test_le_plancher_n_est_pas_un_cliquet(self):
        """🔴 Relecture adverse du 2026-11-26 : la première version prenait
        l'échéance COURANTE pour plancher. Une faute de frappe sur l'amont
        repoussait T2 d'un an ; la faute corrigée, T2 restait en 2027, présenté
        comme « date plancher conservée ». La date légale était perdue."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        self.assertEqual(fields.Datetime.to_string(legale.bf_schedule_floor),
                         "2026-11-30 20:00:00", "le plancher est posé à la création")
        self.projet.bf_schedule_auto = True
        amont.date_deadline = "2027-12-15 20:00:00"     # la faute
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2027-12-16 20:00:00", "un retard repousse")
        amont.date_deadline = "2026-09-21 20:00:00"     # la faute corrigée
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2026-11-30 20:00:00", "et la date légale revient")
        self.assertEqual(fields.Datetime.to_string(legale.bf_schedule_floor),
                         "2026-11-30 20:00:00", "la propagation ne touche pas au plancher")

    def test_le_plancher_se_pose_au_cochage(self):
        tache = self._tache("Assemblée", "2026-11-30 20:00:00")
        self.assertFalse(tache.bf_schedule_floor)
        tache.bf_schedule_never_earlier = True
        self.assertEqual(fields.Datetime.to_string(tache.bf_schedule_floor),
                         "2026-11-30 20:00:00")
        tache.date_deadline = "2026-12-20 20:00:00"
        self.assertEqual(fields.Datetime.to_string(tache.bf_schedule_floor),
                         "2026-11-30 20:00:00", "posé une fois, il ne suit plus l'échéance")

    def test_la_propagation_ne_pose_pas_de_plancher(self):
        """Une tâche cochée sans échéance : la date que la règle lui donne n'est
        pas celle que la personne a voulu protéger."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        neuve = self._tache("Sans date", bf_schedule_mode="computed",
                            bf_schedule_offset=1, bf_schedule_unit="days",
                            bf_schedule_never_earlier=True)
        neuve.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(neuve.date_deadline),
                         "2026-09-22 20:00:00")
        self.assertFalse(neuve.bf_schedule_floor)

    def test_un_plancher_abaisse_a_la_main_laisse_revenir_plus_tot(self):
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        legale.bf_schedule_floor = "2026-10-15 20:00:00"
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(legale.date_deadline),
                         "2026-10-15 20:00:00")

    def test_une_date_tenue_sans_bouger_ne_s_ecrit_pas(self):
        """La ligne de l'aperçu se dit, mais rien ne s'écrit : ni la date, ni
        l'heure de calcul, ni un message de synthèse."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        legale = self._tache("Produire T2", "2026-11-30 20:00:00",
                             bf_schedule_mode="computed",
                             bf_schedule_offset=1, bf_schedule_unit="days",
                             bf_schedule_never_earlier=True)
        legale.depend_on_ids = [(4, amont.id)]
        avant = self.env["mail.message"].search_count(
            [("model", "=", "project.project"), ("res_id", "=", self.projet.id)])
        changements = self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        ligne = [c for c in changements if c["task"] == legale][0]
        self.assertEqual(ligne["new"], ligne["old"])
        self.assertIn("plancher", ligne["reason"])
        self.assertFalse(legale.bf_schedule_computed_on)
        self.assertEqual(self.env["mail.message"].search_count(
            [("model", "=", "project.project"), ("res_id", "=", self.projet.id)]), avant)

    # ------------------------------------- relecture adverse finale (2026-11-26)
    def test_une_copie_repose_son_plancher_depuis_sa_propre_echeance(self):
        """🔴 La copie héritait du plancher de l'original : T2 2027 ramenée au
        30 novembre 2026, avec « sans jamais l'avancer » affiché."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        t2 = self._tache("T2 2026", "2026-11-30 20:00:00", bf_schedule_mode="computed",
                         bf_schedule_offset=1, bf_schedule_unit="days",
                         bf_schedule_never_earlier=True)
        t2.depend_on_ids = [(4, amont.id)]
        copie = t2.copy({"name": "T2 2027", "date_deadline": "2027-11-30 20:00:00",
                         **self._sans_creneau()})
        copie.depend_on_ids = [(4, amont.id)]
        self.assertEqual(fields.Datetime.to_string(copie.bf_schedule_floor),
                         "2027-11-30 20:00:00")
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(copie.date_deadline),
                         "2027-11-30 20:00:00")

    def test_la_recurrence_reporte_le_plancher_comme_l_echeance(self):
        """🔴 La récurrence (3 253 tâches récurrentes chez BF) passe par `copy()` :
        l'occurrence suivante portait le plancher de l'an passé."""
        self.env.user.groups_id = [(4, self.env.ref("project.group_project_recurring_tasks").id)]
        t2 = self._tache("T2 annuelle", "2026-11-30 20:00:00",
                         bf_schedule_mode="computed", bf_schedule_offset=1,
                         bf_schedule_unit="days", bf_schedule_never_earlier=True,
                         recurring_task=True, repeat_interval=1, repeat_unit="year",
                         repeat_type="forever")
        self.assertEqual(fields.Datetime.to_string(t2.bf_schedule_floor),
                         "2026-11-30 20:00:00")
        # Un amont en retard l'a repoussée : l'échéance n'est plus le plancher. Sans
        # le report, la suivante prendrait l'échéance REPOUSSÉE pour plancher.
        t2.date_deadline = "2026-12-16 20:00:00"
        t2.state = "1_done"
        suivante = self.env["project.task"].search(
            [("recurrence_id", "=", t2.recurrence_id.id), ("id", "!=", t2.id)])
        self.assertEqual(len(suivante), 1, "précondition : l'occurrence suivante existe")
        self.assertEqual(fields.Datetime.to_string(suivante.date_deadline),
                         "2027-12-16 20:00:00")
        self.assertEqual(fields.Datetime.to_string(suivante.bf_schedule_floor),
                         "2027-11-30 20:00:00", "le plancher est reporté, pas recopié du retard")

    def test_case_cochee_sans_plancher_le_dit(self):
        """La case sans date ne retient rien : l'explication ne prétend plus le
        contraire."""
        tache = self._tache("Sans date", bf_schedule_mode="computed",
                            bf_schedule_offset=1, bf_schedule_unit="days",
                            bf_schedule_never_earlier=True)
        self.assertFalse(tache.bf_schedule_floor)
        self.assertIn("sans date plancher", tache.bf_schedule_explanation)
        self.assertNotIn("sans jamais l'avancer", tache.bf_schedule_explanation)

    # ------------------- répétition d'un armement sur la base BF (2026-11-26)
    def test_une_tache_fermee_ne_se_redate_jamais(self):
        """🔴 L'aperçu d'un premier armement ramenait une entente signée le
        25 juillet au 2 décembre. Une tâche fermée garde sa date, et cette date
        sert encore de point d'appui."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        signee = self._tache("Entente signée", "2026-07-25 20:00:00",
                             bf_schedule_mode="computed", bf_schedule_offset=1,
                             bf_schedule_unit="days", state="1_done")
        signee.depend_on_ids = [(4, amont.id)]
        suite = self._tache("Suite", bf_schedule_mode="computed",
                            bf_schedule_offset=1, bf_schedule_unit="days")
        suite.depend_on_ids = [(4, signee.id)]
        changements = self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(signee.date_deadline),
                         "2026-07-25 20:00:00", "la date fermée ne bouge pas")
        self.assertFalse([c for c in changements if c["task"] == signee])
        self.assertEqual(fields.Datetime.to_string(suite.date_deadline),
                         "2026-07-26 20:00:00", "TÉMOIN : elle reste un point d'appui")

    def test_l_assistant_n_arme_pas_les_taches_fermees(self):
        gabarit = self.env["project.project"].with_company(self.societe).create({
            "name": "Planification : réseau vivant", "company_id": self.societe.id})

        def tache(nom, **kw):
            return self.env["project.task"].with_company(self.societe).create({
                **self._sans_creneau(), "name": nom, "project_id": gabarit.id,
                "company_id": self.societe.id, **kw})

        faite = tache("Faite en juillet", date_deadline="2026-07-25 20:00:00",
                      state="1_done")
        apres = tache("Ouverte après la faite", depend_on_ids=[(4, faite.id)])
        ensuite = tache("Ouverte ensuite", depend_on_ids=[(4, apres.id)])
        assistant = self.env["bf.task.schedule.wizard"].create({
            "project_id": gabarit.id, "anchor": "2026-12-01 20:00:00"})
        assistant.action_preview()
        assistant.action_apply()
        self.assertEqual(faite.bf_schedule_mode, "manual", "la fermée n'est pas armée")
        self.assertEqual(fields.Datetime.to_string(faite.date_deadline),
                         "2026-07-25 20:00:00")
        # Son prérequis fait, l'ouverte part de l'ancrage, pas du 25 juillet.
        self.assertEqual(apres.bf_schedule_origin, "project_start")
        self.assertEqual(fields.Datetime.to_string(apres.date_deadline),
                         "2026-12-01 20:00:00")
        self.assertEqual(ensuite.bf_schedule_origin, "predecessor_end")
        self.assertTrue(ensuite.date_deadline > apres.date_deadline)

    # ------------------------- créneau bf_time_of_day (1.0.5, 2026-11-27)
    def _creneau(self):
        if "bf.time.of.day" not in self.env:
            self.skipTest("bf_time_of_day absent")
        return self.env["bf.time.of.day"].create({
            "name": "Essai fin de jour", "code": "essai_fin_de_jour", "default_time": 16.0})

    def test_une_tache_a_creneau_ne_boucle_pas(self):
        """🔴 Mesuré en prod le 2026-11-27 : sur une tâche à créneau,
        `bf_time_of_day` recalait l'heure écrite par la propagation, et chaque
        passe suivante voyait un écart et réécrivait (21 tâches sur 22 de
        projet). La seconde passe ne doit rien écrire."""
        creneau = self._creneau()
        amont = self._tache("Amont", "2026-12-01 06:00:00")   # 1 h à Montréal
        aval = self._tache("Aval à créneau", bf_schedule_mode="computed",
                           bf_schedule_offset=2, bf_schedule_unit="work_days")
        aval.write({"time_of_day_id": creneau.id})
        aval.depend_on_ids = [(4, amont.id)]
        # Écrit depuis Auckland : c'est là que le jour glissait.
        taches = self.projet.with_user(self.env.user).with_context(
            tz="Pacific/Auckland")._bf_schedule_taches()
        taches._bf_schedule_appliquer()
        self.assertEqual(self._locale(aval).date().isoformat(), "2026-12-03",
                         "le jour de la règle, à Montréal")
        self.assertEqual(self._locale(aval).hour, 16, "l'heure du créneau")
        deuxieme = taches._bf_schedule_appliquer()
        self.assertFalse([c for c in deuxieme if c["new"] and c["new"] != c["old"]],
                         "la seconde passe n'écrit rien")

    def test_meme_jour_mais_jour_change_reecrit(self):
        """TÉMOIN : la tolérance porte sur l'heure, jamais sur le jour."""
        amont = self._tache("Amont", "2026-12-01 20:00:00")
        aval = self._tache("Aval", "2026-12-02 23:00:00", bf_schedule_mode="computed",
                           bf_schedule_offset=1, bf_schedule_unit="days")
        aval.depend_on_ids = [(4, amont.id)]
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(self._locale(aval).date().isoformat(), "2026-12-02",
                         "même jour : la date stockée est gardée")
        self.assertEqual(fields.Datetime.to_string(aval.date_deadline), "2026-12-02 23:00:00")
        # Un seul jour d'écart doit suffire à réécrire.
        amont.date_deadline = "2026-12-02 20:00:00"
        self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(self._locale(aval).date().isoformat(), "2026-12-03")

    # ------------------------------- tâches archivées (1.0.6, 2026-11-27)
    def test_une_tache_archivee_ne_se_redate_jamais(self):
        """🔴 Armer un projet en prod a redaté une tâche archivée depuis septembre."""
        amont = self._tache("Amont", "2026-09-21 20:00:00")
        archivee = self._tache("Archivée", "2026-07-25 20:00:00", bf_schedule_mode="computed",
                               bf_schedule_offset=1, bf_schedule_unit="days")
        archivee.depend_on_ids = [(4, amont.id)]
        archivee.active = False
        changements = self.projet._bf_schedule_taches()._bf_schedule_appliquer()
        self.assertEqual(fields.Datetime.to_string(archivee.date_deadline), "2026-07-25 20:00:00")
        self.assertFalse([c for c in changements if c["task"] == archivee])

    def test_l_assistant_n_arme_pas_les_archivees(self):
        gabarit = self.env["project.project"].with_company(self.societe).create({
            "name": "Planification : réseau avec archive", "company_id": self.societe.id})

        def tache(nom, **kw):
            return self.env["project.task"].with_company(self.societe).create({
                **self._sans_creneau(), "name": nom, "project_id": gabarit.id,
                "company_id": self.societe.id, **kw})

        tete = tache("Tête", date_deadline="2026-12-01 20:00:00")
        # Sans date : « ne pas toucher aux datées » ne l'épargne pas, seul le
        # filtre des archivées le fait.
        archivee = tache("Archivée", depend_on_ids=[(4, tete.id)])
        ouverte = tache("Ouverte", depend_on_ids=[(4, tete.id)])
        archivee.active = False
        assistant = self.env["bf.task.schedule.wizard"].create({
            "project_id": gabarit.id, "keep_dated": True})
        assistant.action_preview()
        assistant.action_apply()
        self.assertEqual(archivee.bf_schedule_mode, "manual")
        self.assertFalse(archivee.date_deadline)
        self.assertEqual(ouverte.bf_schedule_mode, "computed", "TÉMOIN : l'ouverte est armée")
