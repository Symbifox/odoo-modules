from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.bf_team_space.tests.test_canaux_equipe import CanauxEquipeCommun

SALLE = "https://nc.example.invalid/call/essai"


@tagged("post_install", "-at_install", "bf_team_space_talk")
class TestAppelEquipe(CanauxEquipeCommun):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_calendar_nc_talk.url", "https://nc.example.invalid")
        icp.set_param("bf_calendar_nc_talk.user", "service")
        icp.set_param("bf_calendar_nc_talk.password", "essai")
        cls.canal = cls.Canal.sudo().search([("bf_department_id", "=", cls.dep.id)])

    def setUp(self):
        super().setUp()
        self.salles = []

        def creer(model, nom, organisateur):
            self.salles.append((nom, organisateur))
            return SALLE

        patcher = patch.object(type(self.env["calendar.event"]), "_create_nc_talk_room", creer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_un_membre_lance_l_appel_et_le_lien_est_poste(self):
        url = self.canal.with_user(self.a).bf_espace_appel()
        self.assertEqual(url, SALLE)
        self.assertEqual(self.salles, [(self.canal.name, self.a)])
        dernier = self.canal.message_ids[:1]
        self.assertIn(SALLE, dernier.body)
        self.assertEqual(dernier.author_id, self.a.partner_id)

    def test_chaque_appel_a_sa_salle(self):
        self.canal.with_user(self.a).bf_espace_appel()
        self.canal.with_user(self.b).bf_espace_appel()
        self.assertEqual(len(self.salles), 2)

    def test_un_non_membre_n_appelle_pas(self):
        for usager in (self.d, self.admin):
            with self.assertRaises(AccessError):
                self.canal.with_user(usager).bf_espace_appel()
        self.assertFalse(self.salles, "aucune salle créée pour un refus")

    def test_un_canal_ouvert_n_appelle_que_par_ses_membres(self):
        ouvert = self.Canal.sudo().create({"name": "Ouvert essai", "channel_type": "channel"})
        with self.assertRaises(UserError):
            ouvert.with_user(self.a).bf_espace_appel()
        self.assertFalse(self.salles)

    def test_le_portail_n_appelle_pas(self):
        with self.assertRaises(AccessError):
            self.canal.with_user(self.portail).bf_espace_appel()

    def test_le_bouton_suit_le_reglage(self):
        self.assertTrue(self.canal._bf_espace_infos()["appel"])
        self.env["ir.config_parameter"].sudo().set_param("bf_calendar_nc_talk.password", "")
        self.assertFalse(self.canal._bf_espace_infos()["appel"])

    def test_un_fil_n_appelle_pas(self):
        fil = self.canal.with_user(self.a)._create_sub_channel(name="Fil essai")
        with self.assertRaises(UserError):
            fil.with_user(self.a).bf_espace_appel()
        self.assertFalse(self.salles)

    def test_un_canal_d_equipe_ouvert_n_appelle_que_par_ses_membres(self):
        """Tous les canaux d'équipe naissent réservés ; si un administrateur en ouvre
        un, le lire ne suffit pas encore pour lancer un appel en son nom."""
        self.canal.sudo().bf_equipe_privee = False
        self.canal.with_user(self.d).check_access("read")  # le canal se lit
        with self.assertRaises(AccessError):
            self.canal.with_user(self.d).bf_espace_appel()
        self.assertFalse(self.salles)

    def test_un_canal_archive_n_appelle_pas(self):
        self.canal.sudo().active = False
        with self.assertRaises(UserError):
            self.canal.with_user(self.a).bf_espace_appel()
        self.assertFalse(self.salles)
