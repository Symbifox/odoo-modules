"""La source « nextcloud » des références de pistes.

Les gardes du panneau (`_resolve_path`, `_resolve_path_standalone`) sont
remplacées par des doublures qui notent l'appel et refusent ou acceptent : ce
qu'on éprouve ici, c'est que la résolution les APPELLE avec ce qu'on lui donne,
et rend la même adresse que le panneau.
"""

from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_nextcloud_browser.models.nc_identity import NcNotConnected


class FausseConfig:
    """La configuration que rendent les gardes : on n'en lit que la connexion de la personne."""

    def __init__(self, appels, connectee):
        self.appels, self.connectee = appels, connectee

    def _nc_person(self):
        self.appels.append(("connexion",))
        if not self.connectee:
            raise NcNotConnected("pas connectée")
        return object()


@tagged("post_install", "-at_install")
class TestReferenceNextcloud(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employe = new_test_user(cls.env, login="employe_ncref", groups="base.group_user")
        cls.fiche = cls.env["res.partner"].create({"name": "Fiche NC"})
        cls.Navigateur = type(cls.env["bf.nc.browser"])

    def _resoudre(self, references, refuser=None, connectee=True):
        appels = []

        def garde(nom):
            def _garde(navigateur, *args):
                appels.append((nom, args, navigateur.env.uid))
                if refuser:
                    raise refuser("refusé")
                return FausseConfig(appels, connectee), "/abs", "/racine"
            return _garde

        with patch.object(self.Navigateur, "_resolve_path", garde("fiche")), \
                patch.object(self.Navigateur, "_resolve_path_standalone", garde("racine")):
            resultat = self.env["bf.media.player.reference"].with_user(self.employe)._resoudre(references)
        return resultat, appels

    def test_sur_une_fiche_la_garde_du_panneau_tranche(self):
        ref = {"source": "nextcloud", "model": "res.partner", "res_id": self.fiche.id, "chemin": "Son/a b.ogg"}
        (piste,), appels = self._resoudre([ref])
        self.assertEqual(appels, [("fiche", ("res.partner", self.fiche.id, "Son/a b.ogg"), self.employe.id),
                                  ("connexion",)])
        self.assertEqual(piste["url"], f"/bf_nc_browser/preview?model=res.partner&res_id={self.fiche.id}"
                                       "&rel_path=Son%2Fa+b.ogg")
        self.assertEqual(piste["titre"], "a b.ogg")
        self.assertEqual(piste["ref"], ref)
        for refus in (AccessError, UserError):
            self.assertEqual(self._resoudre([ref], refuser=refus)[0], [None])
        # La personne sans connexion Nextcloud : l'aperçu lui répondrait 403.
        self.assertEqual(self._resoudre([ref], connectee=False)[0], [None])

    def test_a_la_racine_la_garde_de_l_appli_tranche(self):
        ref = {"source": "nextcloud", "racine": True, "chemin": "Musique/x.mp3"}
        (piste,), appels = self._resoudre([ref])
        self.assertEqual(appels, [("racine", ("Musique/x.mp3",), self.employe.id), ("connexion",)])
        self.assertEqual(piste["url"], "/bf_nc_browser/root_preview?rel_path=Musique%2Fx.mp3")
        self.assertEqual(self._resoudre([ref], refuser=AccessError)[0], [None])
        self.assertEqual(self._resoudre([ref], connectee=False)[0], [None])

    def test_les_formes_fausses_n_atteignent_pas_les_gardes(self):
        faux = [
            {"source": "nextcloud", "racine": True, "chemin": "doc.pdf"},
            {"source": "nextcloud", "racine": True, "chemin": ""},
            {"source": "nextcloud", "racine": 1, "chemin": "x.mp3"},
            {"source": "nextcloud", "racine": True, "chemin": "x" * 1001 + ".mp3"},
            {"source": "nextcloud", "model": "pas.un.modele", "res_id": 1, "chemin": "x.mp3"},
            {"source": "nextcloud", "model": "res.partner", "res_id": True, "chemin": "x.mp3"},
            {"source": "nextcloud", "model": "res.partner", "res_id": "1", "chemin": "x.mp3"},
            {"source": "nextcloud", "model": "res.partner", "chemin": "x.mp3"},
        ]
        resultat, appels = self._resoudre(faux)
        self.assertEqual(resultat, [None] * len(faux))
        # `racine: 1` n'est pas `true` : il retombe sur la forme « fiche », sans fiche.
        self.assertEqual(appels, [])
