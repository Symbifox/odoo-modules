from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.bf_team_space.tests.test_canaux_equipe import CanauxEquipeCommun


@tagged("post_install", "-at_install", "bf_team_space_nextcloud")
class TestDossierEquipe(CanauxEquipeCommun):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Config = cls.env["nextcloud.document.config"].sudo()
        # Une configuration d'essai, seule active : rien ne part vers un vrai Nextcloud
        # (aucun appel WebDAV ici, seulement le calcul du point de départ).
        Config.search([]).write({"active": False})
        cls.config = Config.create({
            "name": "Essai dossier", "browser_root_prefix": "/Essai/",
            "nextcloud_base_url": "https://nc.example.invalid", "nextcloud_user": "service",
        })
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_document_nextcloud_sync.default_config_id", cls.config.id)
        cls.groupe = cls.env.ref("bf_nextcloud_browser.group_nc_browser_user")
        (cls.a | cls.d).write({"groups_id": [(4, cls.groupe.id)]})
        cls.canal = cls.Canal.sudo().search([("bf_department_id", "=", cls.dep.id)])

    def test_sans_dossier_pas_de_bouton(self):
        self.assertFalse(self.canal._bf_espace_infos()["dossier"])

    def test_le_dossier_du_departement_ouvre_le_panneau_au_bon_endroit(self):
        self.dep.bf_nc_dossier = "/Essai/Équipes/Atelier"
        self.assertTrue(self.canal._bf_espace_infos()["dossier"])
        depart = self.env["bf.nc.browser"].with_user(self.a).root_record_path(
            "discuss.channel", self.canal.id)
        self.assertEqual(depart["rel_path"], "Équipes/Atelier")

    def test_un_non_membre_n_obtient_pas_le_dossier(self):
        self.dep.bf_nc_dossier = "/Essai/Équipes/Atelier"
        depart = self.env["bf.nc.browser"].with_user(self.d).root_record_path(
            "discuss.channel", self.canal.id)
        self.assertEqual(depart["rel_path"], "", "d lit pas le canal : point de départ vide")

    def test_un_dossier_hors_racine_est_refuse(self):
        for chemin in ("/Ailleurs/Atelier", "/Essai/../Ailleurs", "/", "/Essai", "/Essai/",
                       " /Essai/Équipes", "/Essai/Équipes "):
            with self.assertRaises(ValidationError, msg=chemin):
                self.dep.bf_nc_dossier = chemin
                self.dep.flush_recordset()

    def test_le_dossier_d_un_canal_de_projet_est_celui_du_projet(self):
        projet = self.env["project.project"].create({"name": "Comptoir essai", "user_id": self.a.id})
        projet.message_subscribe(partner_ids=self.b.partner_id.ids)
        self._valider()
        canal = self.Canal.sudo().search([("bf_project_id", "=", projet.id)])
        self.assertTrue(canal)
        self.assertFalse(canal._bf_espace_infos()["dossier"])
        projet.sudo().nc_documents_folder = "/Essai/Clients/Comptoir"
        self.assertTrue(canal._bf_espace_infos()["dossier"])
        depart = self.env["bf.nc.browser"].with_user(self.a).root_record_path("discuss.channel", canal.id)
        self.assertEqual(depart["rel_path"], "Clients/Comptoir")
