# Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
"""Le panneau << Agendas >> de l'app Agenda : un agenda archive n'y figure plus.

Avant la 18.0.1.4.0, archiver un bf.dav.calendar ne le retirait pas de l'ecran : le
panneau liste aussi tout agenda qu'un evenement de la periode affichee pointe,
et archiver un agenda ne touche pas a ses evenements : un agenda et son
double << occupe/libre >> restaient listes apres leur archivage.

La reponse est bornee aux candidats que le panneau tient deja : il demande au
serveur de trancher sur les valeurs qu'il affiche, jamais sur toute la base.
"""
import datetime

from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestPanelCalendars(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Cal = cls.env["bf.dav.calendar"]
        groupe = [(6, 0, [cls.env.ref("base.group_user").id])]
        cls.moi = cls.env["res.users"].create({
            "name": "Panneau Moi", "login": "panneau.moi@example.com",
            "email": "panneau.moi@example.com", "groups_id": groupe})
        cls.autrui = cls.env["res.users"].create({
            "name": "Panneau Autrui", "login": "panneau.autrui@example.com",
            "email": "panneau.autrui@example.com", "groups_id": groupe})
        # Deux agendas vivants, dans un ordre que la sequence decide, et un archive.
        cls.a_second = cls.Cal.create({"name": "Second", "owner_id": cls.moi.id, "sequence": 20})
        cls.a_premier = cls.Cal.create({"name": "Premier", "owner_id": cls.moi.id, "sequence": 10})
        cls.a_archive = cls.Cal.create({"name": "Archive a moi", "owner_id": cls.moi.id})
        cls.a_archive.active = False
        # Chez autrui : un vivant, un archive.
        cls.b_vivant = cls.Cal.create({"name": "Vivant d'autrui", "owner_id": cls.autrui.id})
        cls.b_archive = cls.Cal.create({"name": "Archive d'autrui", "owner_id": cls.autrui.id})
        cls.b_archive.active = False

    @property
    def tous_les_candidats(self):
        """Ce que le panneau tient a l'ecran : les valeurs de ses filtres."""
        return (self.a_premier + self.a_second + self.a_archive
                + self.b_vivant + self.b_archive).ids

    def panneau(self, usager=None, candidats=None):
        if candidats is None:
            candidats = self.tous_les_candidats
        return self.Cal.with_user(usager or self.moi).bf_panel_calendars(candidats)

    def test_mine_ne_porte_que_mes_agendas_vivants_dans_leur_ordre(self):
        p = self.panneau()
        self.assertEqual([c["id"] for c in p["mine"]], [self.a_premier.id, self.a_second.id],
                         "mine doit suivre sequence puis id, et ignorer l'archive")
        self.assertNotIn(self.a_archive.id, [c["id"] for c in p["mine"]])
        self.assertNotIn(self.b_vivant.id, [c["id"] for c in p["mine"]],
                         "un agenda d'autrui n'est pas a moi")
        self.assertEqual({c["display_name"] for c in p["mine"]}, {"Premier", "Second"})

    def test_mon_agenda_archive_est_a_retirer_du_panneau(self):
        self.assertIn(self.a_archive.id, self.panneau()["archived_ids"])

    def test_l_agenda_archive_d_autrui_est_a_retirer_aussi(self):
        """Le cas qui compte : il arrive au panneau par un evenement, pas par mes agendas."""
        self.assertIn(self.b_archive.id, self.panneau()["archived_ids"])

    def test_un_agenda_vivant_d_autrui_reste_listable(self):
        self.assertNotIn(self.b_vivant.id, self.panneau()["archived_ids"])

    def test_le_symptome_vecu_un_agenda_archive_qui_porte_un_evenement_de_la_periode(self):
        debut = datetime.datetime.now() + datetime.timedelta(days=3)
        ev = self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, dont_notify=True).create({
                "name": "Occupe", "start": debut, "stop": debut + datetime.timedelta(hours=1),
                "bf_dav_calendar_id": self.a_archive.id, "user_id": self.moi.id,
                "partner_ids": [(6, 0, [self.moi.partner_id.id])]})
        self.assertTrue(ev.active, "l'evenement reste visible : le lot ne touche pas aux donnees")
        self.assertFalse(ev.bf_dav_calendar_id.active)
        # Le panneau ne demande que sur la valeur portee par cet evenement.
        self.assertIn(self.a_archive.id,
                      self.panneau(candidats=[ev.bf_dav_calendar_id.id])["archived_ids"],
                      "le panneau doit retirer l'agenda archive malgre cet evenement")

    def test_un_usager_sans_agenda_recoit_des_listes_vides_pas_une_erreur(self):
        vierge = self.env["res.users"].create({
            "name": "Panneau Vierge", "login": "panneau.vierge@example.com",
            "email": "panneau.vierge@example.com",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        p = self.panneau(vierge)
        self.assertEqual(p["mine"], [])
        self.assertIn(self.a_archive.id, p["archived_ids"])

    def test_la_reponse_est_bornee_aux_candidats_demandes(self):
        """Minimisation : on ne rend pas les archives que le panneau n'affiche pas."""
        p = self.panneau(candidats=[self.b_archive.id])
        self.assertEqual(p["archived_ids"], [self.b_archive.id])
        self.assertNotIn(self.a_archive.id, p["archived_ids"],
                         "un archive hors candidats n'a pas a sortir")

    def test_sans_candidats_aucune_archive_n_est_rendue(self):
        for candidats in ([], None):
            p = self.Cal.with_user(self.moi).bf_panel_calendars(candidats)
            self.assertEqual(p["archived_ids"], [], "rien a trancher, rien a rendre")
            self.assertEqual([c["id"] for c in p["mine"]],
                             [self.a_premier.id, self.a_second.id],
                             "mine ne depend pas des candidats")
        p = self.Cal.with_user(self.moi).bf_panel_calendars()
        self.assertEqual(p["archived_ids"], [], "argument absent : meme chose")

    def test_une_valeur_qui_n_est_pas_un_id_est_ignoree(self):
        """Un evenement sans agenda porte false cote client ; il ne doit rien casser."""
        p = self.panneau(candidats=[False, None, "7", self.b_archive.id])
        self.assertEqual(p["archived_ids"], [self.b_archive.id])

    def test_mine_ignore_le_contexte_active_test_de_l_appelant(self):
        """Avec active_test=False, mine rendrait l'archive et le correctif s'annulerait.

        Le JS batit << own >> depuis panel.mine sans en retirer les archives : si
        mine suivait le contexte de l'appelant, l'agenda archive reviendrait au
        panneau par cette voie.
        """
        p = self.Cal.with_user(self.moi).with_context(
            active_test=False).bf_panel_calendars(self.tous_les_candidats)
        self.assertEqual([c["id"] for c in p["mine"]], [self.a_premier.id, self.a_second.id])
        self.assertNotIn(self.a_archive.id, [c["id"] for c in p["mine"]])
        self.assertIn(self.a_archive.id, p["archived_ids"],
                      "il reste a retirer, c'est la seule liste qui le nomme")
