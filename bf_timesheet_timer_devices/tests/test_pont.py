"""Le téléphone du chronomètre se voit et se révoque depuis « Mes appareils ».

🔴 Et il ne chasse pas les autres. Deux ponts qui redéfinissent chacun
``SOURCES`` sur la même classe abstraite ne s'additionnent pas : le dernier
chargé gagne, et « Tout retirer » oublie l'autre famille. Éprouvé à côté de
``bf_nfc_devices`` (pastilles).
"""
import base64
import hashlib
import html
import re
import urllib.parse

from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

GROUPES = "base.group_user,hr_timesheet.group_hr_timesheet_user"


def _defi(verificateur):
    condense = hashlib.sha256(verificateur.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(condense).decode().rstrip("=")


def _apparier(env, modele, usager, verificateur="verificateur-du-pont-du-chronometre"):
    Device = env[modele]
    code = Device._issue_pending(usager.id, name="Téléphone du pont",
                                 challenge=_defi(verificateur))
    return Device._exchange(code, verificateur)


@tagged("post_install", "-at_install", "bf_timesheet_timer_devices")
class TestPont(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.personne = new_test_user(cls.env, login="pont_chrono", groups=GROUPES)
        cls.voisine = new_test_user(cls.env, login="pont_voisine", groups=GROUPES)
        cls.appareil, cls.jeton = _apparier(cls.env, "bf.timer.device", cls.personne)

    def test_l_appareil_apparait_dans_mes_appareils(self):
        lignes = self.env["bf.device.registry"].with_user(self.personne)._mes_appareils()
        cle = "bf.timer.device,%d" % self.appareil.id
        ligne = next((l for l in lignes if l["cle"] == cle), None)
        self.assertTrue(ligne)
        self.assertEqual(ligne["module"], "Chronomètre")
        self.assertIn("Chronomètre", ligne["capacites"])

    def test_la_revocation_depuis_la_page_coupe_le_jeton(self):
        Registre = self.env["bf.device.registry"]
        cle = "bf.timer.device,%d" % self.appareil.id
        self.assertFalse(Registre.with_user(self.voisine)._revoquer(cle),
                         "La voisine ne révoque pas le téléphone d'une autre.")
        self.assertTrue(self.env["bf.timer.device"]._resolve(self.jeton))
        self.assertTrue(Registre.with_user(self.personne)._revoquer(cle))
        self.assertFalse(self.appareil.active)
        self.assertFalse(self.env["bf.timer.device"]._resolve(self.jeton))

    def test_tout_revoquer_emporte_le_chronometre(self):
        self.env["bf.device.registry"].with_user(self.personne)._revoquer_tout()
        self.assertFalse(self.env["bf.timer.device"]._resolve(self.jeton))

    def test_le_pont_ne_definit_aucun_attribut_de_classe(self):
        """🔴 Un attribut de classe redéfini ici masquerait celui d'un autre pont."""
        from ..models import bf_device_registry as module
        classe = module.RegistreAppareilsChronometre
        self.assertNotIn("SOURCES", vars(classe))
        self.assertNotIn("CAPACITES", vars(classe))

    def test_les_pastilles_et_le_chronometre_cohabitent(self):
        """Un appareil de CHAQUE famille : listés tous les deux, retirés tous les deux."""
        if "bf.nfc.device" not in self.env:
            self.skipTest("bf_nfc absent de cette base")
        pastille, jeton_pastille = _apparier(self.env, "bf.nfc.device", self.personne)
        Registre = self.env["bf.device.registry"].with_user(self.personne)
        modeles = {l["modele"] for l in Registre._mes_appareils()}
        self.assertEqual(modeles, {"bf.timer.device", "bf.nfc.device"})
        par_source = Registre._capacites_par_source()
        self.assertIn("Chronomètre", par_source.get("bf.timer.device", []))
        self.assertIn("Pastilles NFC", par_source.get("bf.nfc.device", []))
        self.assertEqual(Registre._revoquer_tout(), 2)
        self.assertFalse(self.env["bf.timer.device"]._resolve(self.jeton))
        self.assertFalse(self.env["bf.nfc.device"]._resolve(jeton_pastille))
        self.assertFalse(pastille.active)


@tagged("post_install", "-at_install", "bf_timesheet_timer_devices")
class TestPontNavigateur(HttpCase):

    def test_un_appariement_commence_ne_montre_rien_dans_mes_appareils(self):
        """🔴 Un appariement autorisé mais jamais échangé laisse un appareil en
        attente : il ne doit pas apparaître comme un téléphone apparié.

        Le code ne sort qu'après la page d'accord : on suit le vrai chemin,
        page puis « Autoriser », sans jamais échanger le code."""
        personne = new_test_user(self.env, login="pont_navigateur", groups=GROUPES)
        Registre = self.env["bf.device.registry"].with_user(personne)
        avant = Registre._mes_appareils()
        self.authenticate("pont_navigateur", "pont_navigateur")
        requete = urllib.parse.urlencode({
            "redirect": "com.bluefoxconsultant.chronometre://auth", "state": "x",
            "code_challenge": _defi("forge"), "code_challenge_method": "S256"})
        page = self.url_open("/bf_timer/mobile/v1/auth/start?" + requete,
                             allow_redirects=False)
        self.assertEqual(page.status_code, 200)
        champs = {k: html.unescape(v) for k, v in
                  re.findall(r'name="([a-z_]+)" value="([^"]*)"', page.text)}
        reponse = self.url_open("/bf_timer/mobile/v1/auth/consent",
                                data=dict(champs, decision="allow"), allow_redirects=False)
        self.assertIn("code=", reponse.headers.get("Location", ""))
        self.env.invalidate_all()
        self.assertTrue(self.env["bf.timer.device"].sudo().with_context(active_test=False)
                        .search_count([("user_id", "=", personne.id)]),
                        "L'essai doit laisser un appareil en attente, sinon il ne mesure rien.")
        self.assertEqual(Registre._mes_appareils(), avant)
