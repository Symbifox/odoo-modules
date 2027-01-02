"""Ne pas déranger : ce que le PBX reçoit, sans le pont et
avec un mode armé simulé. Le pont bf_softphone_dnd a ses propres essais."""

from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, tagged


JETON = "jeton-essai-npd-essai"
ROUTE = "/bf_softphone/pbx/v1/dnd"


@tagged("post_install", "-at_install")
class TestNePasDerangerPbx(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("bf_softphone.pbx_wake_token", JETON)
        groupes = [cls.env.ref("base.group_user").id,
                   cls.env.ref("bf_softphone.group_softphone_user").id]
        cls.u = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Poste NPD", "login": "npd.route.essai@essai.invalid",
            "groups_id": [(6, 0, groupes)], "sip_extension": "7102"})

    def demander(self, **data):
        d = {"token": JETON, "ext": "7102", "origin": "external"}
        d.update(data)
        r = self.url_open(ROUTE, data=d)
        return r.status_code, r.text

    def arme(self, valeur=True):
        # Le mode armé que le pont lirait dans bf.dnd. Méthode remplacée sur la
        # classe : seule `_softphone_dnd_active` de res.users est en cause.
        return patch.object(type(self.env["res.users"]), "_softphone_dnd_active",
                            lambda self: valeur, create=False)

    def test_sans_pont_tout_sonne(self):
        self.assertEqual(self.demander(), (200, "ring"))
        self.assertEqual(self.demander(origin="internal"), (200, "ring"))

    def test_jeton_et_formes(self):
        self.assertEqual(self.demander(token="faux"), (403, "ring"))
        self.assertEqual(self.demander(ext="7102' or 1=1"), (400, "ring"))
        self.assertEqual(self.demander(origin="mars"), (400, "ring"))
        # Poste inconnu : sonner, sans dire qu'il n'existe pas.
        self.assertEqual(self.demander(ext="7999"), (200, "ring"))

    def test_mode_arme_applique_les_reglages(self):
        with self.arme():
            self.assertEqual(self.demander(), (200, "voicemail"))
            self.assertEqual(self.demander(origin="internal"), (200, "silent"))
            self.u.with_user(self.u).softphone_dnd_set("external", "silent")
            self.u.with_user(self.u).softphone_dnd_set("internal", "ring")
            self.assertEqual(self.demander(), (200, "silent"))
            self.assertEqual(self.demander(origin="internal"), (200, "ring"))

    def test_erreur_rend_ring(self):
        def casse(self):
            raise RuntimeError("bf.dnd en panne")
        with patch.object(type(self.env["res.users"]), "_softphone_dnd_active", casse):
            self.assertEqual(self.demander(), (200, "ring"))

    def test_usager_archive_ou_portail(self):
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail NPD", "login": "portail.npd.essai@essai.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        portail.sudo().write({"sip_extension": "7103"})
        with self.arme():
            # Un compte portail porteur d'un poste n'est pas un poste.
            self.assertEqual(self.demander(ext="7103"), (200, "ring"))
            self.u.active = False
            self.assertEqual(self.demander(), (200, "ring"))

    def test_reglages_par_la_personne_seulement(self):
        etat = self.u.with_user(self.u).softphone_dnd_state()
        # `available` dépend du pont et de l'interrupteur d'instance : seuls les
        # réglages et l'état au repos sont du ressort de ce module.
        self.assertEqual(set(etat), {"available", "active", "external", "internal"})
        self.assertFalse(etat["active"])
        self.assertEqual((etat["external"], etat["internal"]), ("voicemail", "silent"))
        with self.assertRaises(UserError):
            self.u.with_user(self.u).softphone_dnd_set("external", "explode")
        sans = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Sans tel", "login": "sans.tel.npd@essai.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        with self.assertRaises(AccessError):
            sans.with_user(sans).softphone_dnd_state()
        with self.assertRaises(AccessError):
            sans.with_user(sans).softphone_dnd_set("external", "ring")
