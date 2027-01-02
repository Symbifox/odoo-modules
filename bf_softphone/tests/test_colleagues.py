"""Annuaire des collègues et présence."""

from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from ..models import res_users_colleagues as module_collegues
from ..models.ami import parse_presence

# Sorties RELEVÉES sur un PBX réel (adresses remplacées).
CONTACTS = """\
  Contact:  <Aor/ContactUri..............................> <Hash....> <Status> <RTT(ms)..>
==========================================================================================

  Contact:  7101/sip:0cvmvgru@203.0.113.5:5060;transport=WS 142f40490c Avail       227.344
  Contact:  7101/sip:65rflr0g@203.0.113.5:5060;transport=WS 3a1cc6d8d5 Avail       229.071
  Contact:  7103/sip:aaaa@203.0.113.9:5060;transport=WS 3a1cc6d8d6 Unavail       0.000
  Contact:  trunk_aor/sip:sip.example.net:5060;transpor 0ea18a741b Avail         9.665

Objects found: 4
"""
CANAUX = "\n".join([
    "PJSIP/7102-0000002a!from-internal!7101!1!Up!Dial!PJSIP/7101!7102!!!3!42!b1!u1",
    "Local/7104@wake-sip-00000003;1!wake-sip!7104!5!Up!Wait!1!!!!3!4!!u2",
    "PJSIP/7104-0000002b!from-internal!!1!Ringing!AppDial!(Outgoing Line)!7104!!!3!2!!u3",
])


@tagged("post_install", "-at_install")
class TestPresence(TransactionCase):

    def test_analyse_des_sorties_du_pbx(self):
        p = parse_presence(CONTACTS, CANAUX)
        self.assertEqual(p["7101"], {"contacts": 2, "state": None})
        self.assertEqual(p["7102"], {"contacts": 0, "state": "busy"})
        # Un contact « Unavail » n'a pas répondu : il ne fait pas sonner.
        self.assertEqual(p["7103"], {"contacts": 0, "state": None})
        # La jambe Local/…@wake-sip est le réveil, pas le poste.
        self.assertEqual(p["7104"], {"contacts": 0, "state": "ringing"})
        self.assertNotIn("trunk_aor", [k for k, v in p.items() if v["contacts"]])

    def test_sortie_vide_ou_illisible(self):
        self.assertEqual(parse_presence("", ""), {})
        self.assertEqual(parse_presence("n'importe quoi\n", "a!b"), {})


@tagged("post_install", "-at_install")
class TestCollegues(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupe = cls.env.ref("bf_softphone.group_softphone_user")
        interne = cls.env.ref("base.group_user")
        Users = cls.env["res.users"].with_context(no_reset_password=True)

        def usager(login, ext, groups=(groupe, interne), **kw):
            u = Users.create(dict({
                "name": login.title(), "login": login,
                "groups_id": [(4, g.id) for g in groups]}, **kw))
            if ext:
                u.sudo().write({"sip_extension": ext})
            return u

        cls.moi = usager("moiessai", "7100")
        cls.alice = usager("aliceessaib", "7101")
        cls.bob = usager("bobessaib", "7102")
        cls.carole = usager("caroleessai", "7103")
        cls.dora = usager("doraessai", "7104")
        cls.sans_poste = usager("sansposteessai", False)
        cls.portail = usager("portailessai", "7105",
                             groups=(cls.env.ref("base.group_portal"),))
        cls.autre_societe = cls.env["res.company"].create({"name": "Société fictive essai"})
        cls.ailleurs = usager("ailleursessai", "7106",
                              company_id=cls.autre_societe.id,
                              company_ids=[(6, 0, [cls.autre_societe.id])])
        cls.sans_groupe = usager("nogroupessaib", "7107", groups=(interne,))
        cls.env["sms.archive.mobile.device"].sudo().create({
            "user_id": cls.carole.id, "push_endpoint": "https://push.example.com/x",
        })

    def setUp(self):
        super().setUp()
        module_collegues._PRESENCE_CACHE.update(t=0.0, data=None)

    def _annuaire(self, presence):
        with patch.object(type(self.env["res.users"]), "_softphone_presence",
                          return_value=presence):
            return self.env["res.users"].with_user(self.moi).softphone_colleagues()

    def _par_poste(self, r):
        return {c["ext"]: c for c in r["colleagues"]}

    def test_qui_figure_a_l_annuaire(self):
        r = self._annuaire({})
        postes = set(self._par_poste(r))
        # Collègues internes de la même société, avec un poste ; jamais soi-même.
        self.assertTrue({"7101", "7102", "7103", "7104"} <= postes)
        self.assertNotIn("7100", postes)          # soi-même
        self.assertNotIn("7105", postes)          # portail
        self.assertNotIn("7106", postes)          # autre société
        noms = [c["name"] for c in r["colleagues"]]
        self.assertNotIn("Sansposteessai", noms)  # sans poste
        # Rien d'autre ne sort : ni appareil, ni numéro personnel.
        self.assertEqual(set(r["colleagues"][0]), {"id", "name", "ext", "im_status", "presence"})

    def test_presence_combinee(self):
        presence = parse_presence(CONTACTS, CANAUX)
        p = self._par_poste(self._annuaire(presence))
        self.assertEqual(p["7101"]["presence"], "available")
        self.assertEqual(p["7102"]["presence"], "busy")
        # Rien d'inscrit, mais une app que le push réveille.
        self.assertEqual(p["7103"]["presence"], "mobile")
        self.assertEqual(p["7104"]["presence"], "ringing")

    def test_pbx_muet(self):
        r = self._annuaire(None)
        self.assertFalse(r["pbx"])
        self.assertTrue(all(c["presence"] == "unknown" for c in r["colleagues"]))

    def test_hors_groupe_refuse(self):
        with self.assertRaises(AccessError):
            self.env["res.users"].with_user(self.sans_groupe).softphone_colleagues()

    def test_le_pbx_n_est_interroge_qu_une_fois_par_fenetre(self):
        Ami = type(self.env["bf.softphone.ami"])
        with patch.object(Ami, "is_configured", return_value=True), \
                patch.object(Ami, "presence_snapshot",
                             return_value=parse_presence(CONTACTS, CANAUX)) as sonde:
            Users = self.env["res.users"].with_user(self.moi)
            Users.softphone_colleagues()
            Users.softphone_colleagues()
            self.assertEqual(sonde.call_count, 1)

    def test_pbx_injoignable_ne_casse_pas_l_annuaire(self):
        from odoo.exceptions import UserError
        Ami = type(self.env["bf.softphone.ami"])
        with patch.object(Ami, "is_configured", return_value=True), \
                patch.object(Ami, "presence_snapshot",
                             side_effect=UserError("The PBX cannot be reached.")):
            r = self.env["res.users"].with_user(self.moi).softphone_colleagues()
        self.assertFalse(r["pbx"])
        self.assertTrue(r["colleagues"])
