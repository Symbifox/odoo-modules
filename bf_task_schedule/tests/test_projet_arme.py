# -*- coding: utf-8 -*-
"""Essais du projet ARMÉ sous les droits d'une personne ordinaire (1.0.4).

🔴 A-6, trouvé par la relecture adverse du 2026-10-10 et laissé ouvert : dans un
projet armé, un utilisateur Projet qui n'est pas gestionnaire ne pouvait plus
changer une échéance. Sa modification déclenchait la propagation, qui écrivait
`bf_schedule_last_run` sur le PROJET et y postait le message de synthèse, sous
ses droits à lui : AccessError, et son écriture était annulée. C'est ce défaut
qui interdisait d'armer le moindre projet.

Chaque essai a son TÉMOIN : la correction ne doit pas ouvrir le projet à
l'écriture, seulement laisser passer la tenue que la propagation fait d'elle-même.
"""
from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestProjetArme(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        interne = cls.env.ref("base.group_user")
        cls.membre = Users.create({
            "name": "Armé : membre", "login": "arme.membre",
            "groups_id": [Command.set([interne.id,
                                       cls.env.ref("project.group_project_user").id])]})
        cls.projet = cls.env["project.project"].create({
            "name": "Armé : projet commun", "privacy_visibility": "employees",
            "allow_task_dependencies": True})
        cls.amont = cls._creer("Armé : amont", date_deadline="2026-09-21 20:00:00")
        cls.aval = cls._creer("Armé : aval", bf_schedule_mode="computed",
                              bf_schedule_origin="predecessor_end",
                              bf_schedule_offset=1, bf_schedule_unit="days",
                              depend_on_ids=[Command.link(cls.amont.id)])
        cls.projet.bf_schedule_auto = True

    @classmethod
    def _creer(cls, nom, **vals):
        valeurs = {"name": nom, "project_id": cls.projet.id}
        if "time_of_day_id" in cls.env["project.task"]._fields:
            valeurs["time_of_day_id"] = False   # voir test_propagation._tache
        valeurs.update(vals)
        return cls.env["project.task"].create(valeurs)

    def _messages_du_projet(self):
        return self.env["mail.message"].search(
            [("model", "=", "project.project"), ("res_id", "=", self.projet.id)])

    def test_00_preconditions(self):
        """Sans ces faits, l'essai A-6 ne prouverait rien."""
        Projet = self.env["project.project"].with_user(self.membre)
        self.assertFalse(Projet.has_access("write"),
                         "le membre ne doit PAS pouvoir écrire un projet")
        self.assertTrue(self.amont.with_user(self.membre).has_access("write"))
        self.assertTrue(self.projet.bf_schedule_auto)

    def test_a6_un_membre_change_une_echeance_dans_un_projet_arme(self):
        """🔴 Le défaut : AccessError, et l'échéance du membre annulée."""
        avant = self._messages_du_projet()
        self.amont.with_user(self.membre).date_deadline = "2026-09-28 20:00:00"
        self.assertEqual(fields.Datetime.to_string(self.amont.date_deadline),
                         "2026-09-28 20:00:00", "l'écriture du membre passe")
        self.assertEqual(fields.Datetime.to_string(self.aval.date_deadline),
                         "2026-09-29 20:00:00", "et le réseau suit")
        self.assertTrue(self.projet.bf_schedule_last_run,
                        "la tenue du projet est faite")
        nouveaux = self._messages_du_projet() - avant
        self.assertEqual(len(nouveaux), 1, "un seul message de synthèse")
        self.assertIn("Armé : aval", nouveaux.body)
        self.assertEqual(nouveaux.author_id, self.membre.partner_id,
                         "signé par la personne dont le geste a tout déclenché")

    def test_a6_temoin_le_projet_reste_ferme_au_membre(self):
        """La tenue passe ; le reste du projet, non. Sans ce témoin, un `sudo`
        posé trop haut passerait inaperçu."""
        projet = self.projet.with_user(self.membre)
        for vals in ({"bf_schedule_auto": False},
                     {"bf_schedule_last_run": fields.Datetime.now()},
                     {"bf_schedule_anchor": "2026-01-01 12:00:00"},
                     {"name": "renommé"}):
            with self.assertRaises(AccessError, msg=str(vals)):
                projet.write(vals)
        self.assertTrue(self.projet.bf_schedule_auto)

    def test_a6_le_geste_du_membre_ne_touche_que_ce_qu_il_lit(self):
        """🔴 La tenue en superutilisateur, pas la replanification.

        Mutation survivante du 2026-11-26 : `projet.sudo()._bf_schedule_replanifier()`
        dans `write` passait toute la suite. Or un projet sans société peut porter
        une tâche d'une AUTRE société, que le membre ne lit pas. En
        superutilisateur, son geste la redaterait, et le message de synthèse,
        posté sur un projet qu'il lit, lui donnerait son NOM. Sous ses droits, il
        ne la voit pas : elle attend le planificateur de nuit.
        """
        autre = self.env["res.company"].create({"name": "Armé : autre société"})
        cachee = self._creer("ARMÉ-CACHÉE autre société", company_id=autre.id,
                             bf_schedule_mode="computed",
                             bf_schedule_origin="predecessor_end",
                             bf_schedule_offset=1, bf_schedule_unit="days",
                             depend_on_ids=[Command.link(self.amont.id)])
        self.assertFalse(self.env["project.task"].with_user(self.membre).search(
            [("id", "=", cachee.id)]), "précondition : le membre ne la lit pas")
        avant = self._messages_du_projet()
        self.amont.with_user(self.membre).date_deadline = "2026-09-28 20:00:00"
        self.assertFalse(cachee.date_deadline, "son geste ne la redate pas")
        corps = " ".join((self._messages_du_projet() - avant).mapped("body"))
        self.assertNotIn("ARMÉ-CACHÉE", corps, "et le message ne la nomme pas")
        # TÉMOIN : le même geste redate la tâche lisible, et la nuit redate l'autre.
        self.assertEqual(fields.Datetime.to_string(self.aval.date_deadline),
                         "2026-09-29 20:00:00")
        avant_nuit = self._messages_du_projet()
        self.env["project.project"]._bf_schedule_cron()
        self.assertEqual(fields.Datetime.to_string(cachee.date_deadline),
                         "2026-09-29 20:00:00")
        # 🔴 Relecture adverse du 2026-11-26 : la note de la NUIT, posée sur un
        # projet que le membre lit, nommait la tâche cachée (vrai depuis la 1.0.1).
        corps_nuit = " ".join((self._messages_du_projet() - avant_nuit).mapped("body"))
        self.assertNotIn("ARMÉ-CACHÉE", corps_nuit)

    def test_le_message_ne_nomme_que_ce_que_tout_lecteur_du_projet_lit(self):
        """🔴 Relecture adverse du 2026-11-26 : le membre lit une tâche de SA
        société dans un projet sans société ; un lecteur d'une autre société lit
        le projet, donc la note, mais pas la tâche. La note la nommait, avec son
        échéance. Le critère n'est pas « lisible par l'auteur » mais « lisible par
        tout lecteur du projet »."""
        a_lui = self._creer("ARMÉ-SOCIÉTÉ du membre",
                            company_id=self.membre.company_id.id,
                            bf_schedule_mode="computed",
                            bf_schedule_origin="predecessor_end",
                            bf_schedule_offset=1, bf_schedule_unit="days",
                            depend_on_ids=[Command.link(self.amont.id)])
        self.assertFalse(self.projet.company_id, "précondition : projet sans société")
        self.assertTrue(a_lui.with_user(self.membre).has_access("read"))
        avant = self._messages_du_projet()
        self.amont.with_user(self.membre).date_deadline = "2026-09-28 20:00:00"
        self.assertEqual(fields.Datetime.to_string(a_lui.date_deadline),
                         "2026-09-29 20:00:00", "la date bouge quand même")
        corps = " ".join((self._messages_du_projet() - avant).mapped("body"))
        self.assertNotIn("ARMÉ-SOCIÉTÉ", corps, "mais la note ne la nomme pas")
        # 🔴 Relecture adverse finale : tue au projet, elle était redatée sans
        # aucune trace. Elle en reçoit une sur son propre fil.
        trace = self.env["mail.message"].search(
            [("model", "=", "project.task"), ("res_id", "=", a_lui.id),
             ("body", "ilike", "2026-09-29 20:00:00")])
        self.assertEqual(len(trace), 1, "une trace sur le fil de la tâche tue")
        # TÉMOIN : la tâche sans société, elle, est nommée, et le compte ne
        # compte que ce qui est nommé.
        self.assertIn("Armé : aval", corps)
        self.assertIn("<strong>1</strong>", corps)

    def test_temoin_le_message_nomme_les_taches_de_la_societe_du_projet(self):
        """TÉMOIN du filtre : dans un projet d'une société, ses tâches sont
        lisibles par tout lecteur du projet, et la note les nomme."""
        societe = self.membre.company_id
        projet = self.env["project.project"].create({
            "name": "Armé : projet de société", "privacy_visibility": "employees",
            "allow_task_dependencies": True, "company_id": societe.id})
        amont = self._creer("Armé : amont société", project_id=projet.id,
                            company_id=societe.id, date_deadline="2026-09-21 20:00:00")
        self._creer("ARMÉ-NOMMÉE de la société", project_id=projet.id,
                    company_id=societe.id, bf_schedule_mode="computed",
                    bf_schedule_origin="predecessor_end", bf_schedule_offset=1,
                    bf_schedule_unit="days", depend_on_ids=[Command.link(amont.id)])
        projet.bf_schedule_auto = True
        amont.with_user(self.membre).date_deadline = "2026-09-28 20:00:00"
        corps = " ".join(self.env["mail.message"].search(
            [("model", "=", "project.project"), ("res_id", "=", projet.id)]).mapped("body"))
        self.assertIn("ARMÉ-NOMMÉE", corps)

    def test_portail_coche_et_date_sa_tache_sans_refus(self):
        """Relecture adverse finale : un collaborateur portail qui date une tâche
        « Ne jamais avancer » était refusé sur `bf_schedule_floor`, un champ
        qu'il n'a pas tapé (régression de la 1.0.4 au tour 1)."""
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Armé : portail", "login": "arme.portail",
            "groups_id": [Command.set([self.env.ref("base.group_portal").id])]})
        partage = self.env["project.project"].create({
            "name": "Armé : projet partagé", "privacy_visibility": "portal"})
        self.env["project.collaborator"].create({
            "project_id": partage.id, "partner_id": portail.partner_id.id})
        partage.message_subscribe(partner_ids=portail.partner_id.ids)
        tache = self._creer("Armé : tâche partagée", project_id=partage.id,
                            bf_schedule_mode="computed", bf_schedule_never_earlier=True)
        self.assertFalse(tache.bf_schedule_floor)
        tache.with_user(portail).write({"date_deadline": "2026-12-01 20:00:00"})
        self.assertEqual(fields.Datetime.to_string(tache.bf_schedule_floor),
                         "2026-12-01 20:00:00")

    def test_limite_connue_le_portail_reste_refuse_dans_un_projet_arme(self):
        """⚠️ LIMITE CONNUE, inchangée depuis la 1.0.1 (relectures adverses du
        2026-11-26) : dans un projet partagé ARMÉ, un collaborateur portail ne
        peut pas changer une échéance. La propagation lit le calendrier de la
        société sous ses droits (`resource.calendar`) et refuse, et son
        écriture est annulée. L'ouvrir ferait entrer le portail dans la
        propagation : décision à prendre à part, avec sa propre relecture. Cet
        essai constate la limite ; s'il rougit, c'est qu'elle a bougé."""
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Armé : portail 2", "login": "arme.portail2",
            "groups_id": [Command.set([self.env.ref("base.group_portal").id])]})
        partage = self.env["project.project"].create({
            "name": "Armé : partagé armé", "privacy_visibility": "portal",
            "allow_task_dependencies": True})
        self.env["project.collaborator"].create({
            "project_id": partage.id, "partner_id": portail.partner_id.id})
        partage.message_subscribe(partner_ids=portail.partner_id.ids)
        amont = self._creer("Armé : amont partagé", project_id=partage.id,
                            date_deadline="2026-09-21 20:00:00")
        aval = self._creer("Armé : aval partagé", project_id=partage.id,
                           bf_schedule_mode="computed", bf_schedule_offset=1,
                           bf_schedule_unit="days",
                           depend_on_ids=[Command.link(amont.id)])
        # TÉMOIN : désarmé, le même geste passe.
        amont.with_user(portail).write({"date_deadline": "2026-09-25 20:00:00"})
        self.assertEqual(fields.Datetime.to_string(amont.date_deadline),
                         "2026-09-25 20:00:00")
        partage.bf_schedule_auto = True
        with self.assertRaises(AccessError):
            with self.env.cr.savepoint():
                amont.with_user(portail).write({"date_deadline": "2026-09-28 20:00:00"})
        self.assertEqual(fields.Datetime.to_string(amont.date_deadline),
                         "2026-09-25 20:00:00")
        self.assertFalse(aval.date_deadline)
