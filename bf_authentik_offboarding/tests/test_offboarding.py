"""Le pont Authentik → Odoo, et surtout ce qu'il REFUSE d'archiver.

Ce module archive des comptes : un défaut n'y dérange pas
une personne, il enferme dehors quelqu'un qui travaille. Les essais sont donc
écrits à l'envers de l'habitude — ce qui doit NE PAS arriver d'abord.

L'IdP n'est jamais joint : `_lire_desactives` est remplacé par une liste, ce
qui est exactement la raison pour laquelle il est séparé du reste.
"""
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestDepartsAuthentik(TransactionCase):
    """🔴 `post_install` n'est pas décoratif, et ce n'est pas une préférence.

    Ce module ne dépend que de `base`, donc il se charge TRÈS tôt. Ses essais
    d'installation tournent alors dans un registre où `mail` et `account` n'ont
    pas encore étendu `res.users` et `res.partner` — mais dont les COLONNES
    existent déjà en base, en NOT NULL. Un simple `res.users.create()` y meurt
    sur « null value in column "notification_type" », puis sur
    « autopost_bills », sans que rien de tout cela parle du module éprouvé.

    C'est aussi ce qui faisait tomber les essais de `bf_devices` : le même
    mécanisme, deux colonnes différentes.
    """

    def setUp(self):
        super().setUp()
        self.Pont = self.env["bf.authentik.offboarding"]
        self.icp = self.env["ir.config_parameter"].sudo()
        self.icp.set_param("bf_authentik.base_url", "https://auth.example.test")
        self.icp.set_param("bf_authentik.api_token", "jeton-de-banc")
        self.interne = self.env.ref("base.group_user").id

    def _usager(self, login, oauth=None):
        vals = {"name": login, "login": login, "groups_id": [(4, self.interne)]}
        if oauth:
            vals["oauth_uid"] = oauth
            fournisseur = self.env["auth.oauth.provider"].sudo().search([], limit=1)
            if fournisseur:
                vals["oauth_provider_id"] = fournisseur.id
        return self.env["res.users"].create(vals)

    def _exige_oauth(self):
        """`auth_oauth` est optionnel : sans lui, `oauth_uid` n'existe pas et
        l'appariement ne lit que `login`. Ces essais n'ont alors rien à dire."""
        if "oauth_uid" not in self.env["res.users"]._fields:
            self.skipTest("auth_oauth absent : pas de champ oauth_uid")

    def _passe(self, comptes, actives=()):
        with patch.object(type(self.Pont), "_lire_desactives",
                          lambda s, base, jeton: comptes), \
                patch.object(type(self.Pont), "_adresses_actives",
                             lambda s, base, jeton: set(actives)):
            return self.Pont._cron_synchroniser()

    # ── Ce qui NE doit PAS arriver ───────────────────────────────────────

    def test_desarme_par_defaut_rien_n_est_archive(self):
        """🔴 L'état qu'on obtient sans rien configurer est l'état sûr."""
        personne = self._usager("partante@example.test")
        bilan = self._passe([{"email": "partante@example.test", "is_active": False}])
        self.assertEqual(bilan["apparies"], 1)
        self.assertEqual(bilan["archives"], 0)
        self.assertEqual(bilan["raison"], "non_arme")
        self.assertTrue(personne.active, "une passe à blanc n'archive rien")

    def test_un_compte_sans_adresse_n_apparie_rien(self):
        """Comptes de service et avant-postes : aucune adresse, donc écartés
        sans liste de noms à maintenir."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        avant = self.env["res.users"].search_count([("active", "=", True)])
        bilan = self._passe([
            {"username": "ak-outpost-abc", "email": "", "is_active": False},
            {"username": "svc-ldap", "is_active": False},
        ])
        self.assertEqual(bilan["apparies"], 0)
        self.assertEqual(bilan["archives"], 0)
        self.assertEqual(
            avant, self.env["res.users"].search_count([("active", "=", True)]))

    def test_une_adresse_inconnue_n_archive_personne(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        bilan = self._passe([{"email": "jamais-vu@example.test", "is_active": False}])
        self.assertEqual(bilan["apparies"], 0)

    def test_un_appariement_ambigu_n_archive_personne(self):
        """🔴 Deux comptes sur la même adresse est un défaut de DONNÉES, pas
        une permission d'en archiver un au hasard."""
        self._exige_oauth()
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        un = self._usager("double@example.test")
        deux = self.env["res.users"].create({
            "name": "double bis", "login": "autre@example.test",
            "oauth_uid": "double@example.test",
            "groups_id": [(4, self.interne)],
        })
        bilan = self._passe([{"email": "double@example.test", "is_active": False}])
        self.assertEqual(bilan["apparies"], 0)
        self.assertTrue(un.active)
        self.assertTrue(deux.active)

    def test_le_superutilisateur_est_protege(self):
        """⚠️ `__system__` est INACTIF d'origine dans Odoo 18, donc
        l'appariement ne le trouve même pas (il filtre sur les actifs). La
        garde se vérifie donc là où elle vit, et pas par un détour qui passerait
        pour vert sans rien éprouver."""
        racine = self.env.ref("base.user_root")
        self.assertTrue(self.Pont._protege(racine))

    def test_le_dernier_interne_actif_est_protege(self):
        """🔴 Archiver celui-là ferme la porte pour tout le monde, y compris
        pour celui qui viendrait la rouvrir."""
        seule = self._usager("seule@example.test")
        autres = self.env["res.users"].sudo().search([
            ("share", "=", False), ("active", "=", True), ("id", "!=", seule.id),
        ])
        self.assertFalse(self.Pont._protege(seule),
                         "tant qu'il en reste d'autres, elle n'est pas protégée")
        autres.write({"active": False})
        self.assertTrue(self.Pont._protege(seule))

    def test_un_lot_trop_gros_n_archive_RIEN(self):
        """🔴 Rien du tout, et pas « les trois premiers ».

        Une désactivation de masse chez l'IdP, un jeton périmé qui rend une
        page vide ou un mauvais domaine ne doivent pas vider la maison. Et une
        exécution PARTIELLE transformerait le signal en dégât qu'on ne
        remarque pas.
        """
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        self.icp.set_param("bf_authentik.archive_max", "2")
        gens = [self._usager("p%d@example.test" % i) for i in range(3)]
        bilan = self._passe([{"email": u.login, "is_active": False} for u in gens])
        self.assertEqual(bilan["raison"], "plafond")
        self.assertEqual(bilan["archives"], 0)
        for u in gens:
            self.assertTrue(u.active, "aucun ne doit partir quand le lot déborde")

    def test_un_idp_injoignable_est_une_passe_sans_effet(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")

        def boum(self, base, jeton):
            raise RuntimeError("connexion refusée")

        with patch.object(type(self.Pont), "_lire_desactives", boum):
            bilan = self.Pont._cron_synchroniser()
        self.assertEqual(bilan["raison"], "injoignable")
        self.assertTrue(personne.active)

    def test_sans_configuration_la_passe_sort_tout_de_suite(self):
        self.icp.set_param("bf_authentik.base_url", "")
        bilan = self.Pont._cron_synchroniser()
        self.assertEqual(bilan["raison"], "non_configure")

    def test_un_usager_portail_n_est_pas_apparie(self):
        """Le pont ne parle que des internes : un compte de partage n'a pas de
        surface mobile à couper, et l'archiver casserait un portail client."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        portail = self.env["res.users"].create({
            "name": "client", "login": "client@example.test",
            "groups_id": [(4, self.env.ref("base.group_portal").id)],
        })
        self.assertTrue(portail.share)
        bilan = self._passe([{"email": "client@example.test", "is_active": False}])
        self.assertEqual(bilan["apparies"], 0)
        self.assertTrue(portail.active)

    def test_la_passe_consulte_bel_et_bien_la_protection(self):
        """🔴 Trouvé par mutation : `_protege` était éprouvé, son APPEL non.

        Un essai qui interroge une garde directement ne dit rien du fait
        qu'elle soit branchée. Ici la seule candidate est la dernière interne
        active : la passe doit sortir sans rien archiver.
        """
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        seule = self._usager("seule@example.test")
        self.env["res.users"].sudo().search([
            ("share", "=", False), ("active", "=", True), ("id", "!=", seule.id),
        ]).write({"active": False})

        bilan = self._passe([{"email": "seule@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 0)
        seule.invalidate_recordset(["active"])
        self.assertTrue(seule.sudo().active,
                        "la dernière personne à pouvoir rouvrir la porte reste dedans")

    def test_un_oauth_uid_vide_n_apparie_pas_un_compte_sans_adresse(self):
        """🔴 Trouvé par mutation : le refus d'une adresse vide n'était pas
        éprouvé, parce qu'aucun usager du banc ne portait de champ VIDE.

        Une chaîne vide n'est pas NULL : `=ilike ''` l'attrape. Un compte de
        service Authentik, qui n'a pas d'adresse, apparierait alors l'usager
        dont l'`oauth_uid` est vide — et il serait archivé.
        """
        self._exige_oauth()
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        victime = self._usager("victime@example.test")
        # Le vide se pose en SQL : l'ORM range volontiers un `False` en NULL.
        # ⚠️ Et il faut n'en laisser QU'UN, sinon la garde d'ambiguïté attrape
        # le cas à la place de celle qu'on éprouve, et la mutation survit en
        # passant pour verte. Mesuré au banc : `admin` porte lui-même un
        # `oauth_uid` VIDE, ce qui rend cette garde bien plus utile qu'elle
        # n'en a l'air.
        self.env.flush_all()
        # ⚠️ Une valeur DISTINCTE par ligne : `oauth_uid` porte une contrainte
        # d'unicité par fournisseur, et poser la même partout la viole.
        self.env.cr.execute(
            "UPDATE res_users SET oauth_uid = 'pose-' || id::text "
            "WHERE oauth_uid = '' OR oauth_uid IS NULL")
        self.env.cr.execute(
            "UPDATE res_users SET oauth_uid = '' WHERE id = %s", (victime.id,))
        self.env.invalidate_all()

        bilan = self._passe([{"username": "ak-outpost-abc", "email": "",
                              "is_active": False}])
        self.assertEqual(bilan["apparies"], 0)
        self.assertTrue(victime.sudo().active,
                        "un compte de machine ne doit archiver personne")

    # ── Ce qui doit arriver ──────────────────────────────────────────────

    def test_arme_le_compte_apparie_est_archive(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")
        bilan = self._passe([{"email": "partante@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 1)
        personne.invalidate_recordset(["active"])
        self.assertFalse(personne.sudo().active)

    def test_l_appariement_se_fait_aussi_par_oauth_uid(self):
        """⚠️ Mesuré : Odoo garde l'ADRESSE comme `oauth_uid`,
        pas l'`uuid` d'Authentik. Les deux côtés portent donc la même clé, et
        une personne dont le login Odoo diffère de son adresse s'apparie
        quand même."""
        self._exige_oauth()
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("login-interne", oauth="vraie@example.test")
        bilan = self._passe([{"email": "vraie@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 1)
        personne.invalidate_recordset(["active"])
        self.assertFalse(personne.sudo().active)

    def test_un_souligne_n_est_pas_un_joker(self):
        """🔴 `=ilike` est un LIKE : sans échappement, `_` vaut n'importe quel
        caractère. Le compte désactivé « j_hn@… » archivait alors « john@… »,
        et une personne qui peut modifier son adresse chez l'IdP choisissait
        qui partait à sa place."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        collegue = self._usager("john@example.test")
        bilan = self._passe([{"email": "j_hn@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 0)
        collegue.invalidate_recordset(["active"])
        self.assertTrue(collegue.sudo().active)

    def test_un_pourcent_n_est_pas_un_joker(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        collegue = self._usager("collegue@example.test")
        bilan = self._passe([{"email": "col%@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 0)
        collegue.invalidate_recordset(["active"])
        self.assertTrue(collegue.sudo().active)

    def test_une_adresse_qui_porte_un_souligne_s_apparie_encore(self):
        """L'échappement ne doit pas empêcher le vrai départ."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("jean_paul@example.test")
        bilan = self._passe([{"email": "Jean_Paul@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 1)
        personne.invalidate_recordset(["active"])
        self.assertFalse(personne.sudo().active)

    def test_un_lot_ne_vide_jamais_la_maison(self):
        """🔴 Chaque usager seul n'est pas « le dernier », mais le lot entier
        l'est : rien n'est archivé."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        self.icp.set_param("bf_authentik.archive_max", "1000")
        # Au moins trois internes : aucun n'est « le dernier » à lui seul.
        self._usager("un@example.test")
        self._usager("deux@example.test")
        internes = self.env["res.users"].search(
            [("share", "=", False), ("active", "=", True)])
        bilan = self._passe([{"email": u.login, "is_active": False}
                             for u in internes])
        self.assertEqual(bilan["archives"], 0)
        self.assertEqual(bilan.get("raison"), "dernier_interne")
        self.assertEqual(self.env["res.users"].search_count(
            [("share", "=", False), ("active", "=", True)]), len(internes))

    def test_une_adresse_encore_active_chez_l_idp_n_est_pas_un_depart(self):
        """🔴 Un compte désactivé qui emprunte l'adresse d'un collègue dont le
        compte Authentik est actif n'archive pas ce collègue."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        collegue = self._usager("collegue@example.test")
        bilan = self._passe([{"email": "collegue@example.test", "is_active": False}],
                            actives={"collegue@example.test"})
        self.assertEqual(bilan["archives"], 0)
        collegue.invalidate_recordset(["active"])
        self.assertTrue(collegue.sudo().active)

    def test_le_refiltrage_exact_tranche_apres_la_base(self):
        """🔴 Avec `unaccent`, la base rend « jose@ » pour « josé@ » (et `_`
        pour « ＿ »). On simule cette base trop large : Python doit trancher."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        jose = self._usager("jose@example.test")
        Users = type(self.env["res.users"])
        vrai_search = Users.search

        def search_large(recs, domaine, *a, **k):
            if any(isinstance(t, tuple) and t[1] == "=ilike" for t in domaine):
                return jose
            return vrai_search(recs, domaine, *a, **k)

        with patch.object(Users, "search", search_large):
            bilan = self._passe([{"email": "josé@example.test", "is_active": False},
                                 {"email": "jose\uff3f@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 0)
        jose.invalidate_recordset(["active"])
        self.assertTrue(jose.sudo().active)

    def _faux_idp(self, pages):
        """Un faux Authentik : `pages` = liste de (résultats, page suivante).

        Il imite le vrai pour ce qui compte ici : le filtre `email` de l'API
        est exact et sensible à la casse, donc le module ne s'en sert pas et
        lit toute la liste des comptes actifs.
        """
        appels = iter(pages)

        class Reponse:
            status_code = 200

            def __init__(self, corps):
                self.corps = corps

            def raise_for_status(self):
                return None

            def json(self):
                return self.corps

        def get(url, **kw):
            page = next(appels)
            if isinstance(page, dict):  # corps brut, pour les réponses mal formées
                return Reponse(page)
            resultats, suivante = page
            return Reponse({"results": resultats, "pagination": {"next": suivante}})
        return patch(
            "odoo.addons.bf_authentik_offboarding.models.bf_authentik_offboarding.requests.get",
            get)

    def test_l_adresse_active_se_compare_sans_egard_a_la_casse(self):
        """🔴 Marie est active sous « Marie.Tremblay@ » ; un ancien compte
        désactivé porte « marie.tremblay@ ». Le filtre `email` de l'API, exact,
        ne la trouvait pas : elle était archivée."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        marie = self._usager("marie.tremblay@example.test")
        with patch.object(type(self.Pont), "_lire_desactives",
                          lambda s, base, jeton: [{"email": "marie.tremblay@example.test",
                                                   "is_active": False}]), \
                self._faux_idp([([{"email": "Autre@example.test"}], 2),
                                ([{"email": "Marie.Tremblay@example.test"}], None)]):
            bilan = self.Pont._cron_synchroniser()
        self.assertEqual(bilan["archives"], 0)
        marie.invalidate_recordset(["active"])
        self.assertTrue(marie.sudo().active)

    def test_une_liste_d_actifs_tronquee_est_un_doute(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")
        sans_fin = [([{"email": "x%d@example.test" % i}], i + 2) for i in range(60)]
        with patch.object(type(self.Pont), "_lire_desactives",
                          lambda s, base, jeton: [{"email": "partante@example.test",
                                                   "is_active": False}]), \
                self._faux_idp(sans_fin):
            bilan = self.Pont._cron_synchroniser()
        self.assertEqual(bilan.get("raison"), "actifs_illisibles")
        personne.invalidate_recordset(["active"])
        self.assertTrue(personne.sudo().active)

    def test_une_reponse_mal_formee_n_est_pas_une_liste_vide(self):
        """🔴 Un 200 sans `results` lu comme « aucun actif » faisait tomber la
        garde 3 : la collègue était archivée."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        collegue = self._usager("collegue@example.test")
        for corps in ({}, {"results": None, "pagination": {}}, {"detail": "ok"}):
            with patch.object(type(self.Pont), "_lire_desactives",
                              lambda s, base, jeton: [{"email": "collegue@example.test",
                                                       "is_active": False}]), \
                    self._faux_idp([corps]):
                bilan = self.Pont._cron_synchroniser()
            self.assertEqual(bilan.get("raison"), "actifs_illisibles", corps)
        collegue.invalidate_recordset(["active"])
        self.assertTrue(collegue.sudo().active)

    def test_le_plafond_compte_les_departs_apres_la_garde_des_actifs(self):
        """Trois anciens comptes épargnés et un vrai départ, plafond à 1 : le
        vrai départ passe."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        self.icp.set_param("bf_authentik.archive_max", "1")
        for i in range(3):
            self._usager("ancien%d@example.test" % i)
        partante = self._usager("partante@example.test")
        comptes = [{"email": "ancien%d@example.test" % i, "is_active": False}
                   for i in range(3)]
        comptes.append({"email": "partante@example.test", "is_active": False})
        bilan = self._passe(comptes, actives={"ancien%d@example.test" % i
                                              for i in range(3)})
        self.assertEqual(bilan["raison"], "ok")
        self.assertEqual(bilan["archives"], 1)
        partante.invalidate_recordset(["active"])
        self.assertFalse(partante.sudo().active)

    def test_une_liste_de_desactives_tronquee_se_dit(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        sans_fin = [([{"email": "x%d@example.test" % i, "is_active": False}], i + 2)
                    for i in range(60)]
        with patch.object(type(self.Pont), "_adresses_actives",
                          lambda s, base, jeton: set()), \
                self._faux_idp(sans_fin), \
                self.assertLogs("odoo.addons.bf_authentik_offboarding", "WARNING") as journal:
            bilan = self.Pont._cron_synchroniser()
        self.assertTrue(bilan["tronque"])
        self.assertEqual(bilan["lus"], 50)
        self.assertTrue(any("tronquée" in ligne for ligne in journal.output))

    def test_un_compte_que_la_reponse_dit_actif_n_est_pas_un_depart(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("active@example.test")
        bilan = self._passe([{"email": "active@example.test", "is_active": True}])
        self.assertEqual(bilan["archives"], 0)
        personne.invalidate_recordset(["active"])
        self.assertTrue(personne.sudo().active)

    def test_une_base_en_http_n_est_pas_lue(self):
        """Le jeton d'administration ne voyage jamais en clair."""
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        self.icp.set_param("bf_authentik.base_url", "http://auth.example.test")
        personne = self._usager("partante@example.test")
        bilan = self._passe([{"email": "partante@example.test", "is_active": False}])
        self.assertEqual(bilan.get("raison"), "non_https")
        personne.invalidate_recordset(["active"])
        self.assertTrue(personne.sudo().active)

    def test_une_adresse_qui_n_est_pas_du_texte_ne_casse_pas_la_passe(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")
        bilan = self._passe([{"email": ["x"], "is_active": False},
                             {"email": "partante@example.test", "is_active": False}])
        self.assertEqual(bilan["archives"], 1)
        personne.invalidate_recordset(["active"])
        self.assertFalse(personne.sudo().active)

    def test_l_adresse_se_compare_sans_egard_a_la_casse(self):
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")
        bilan = self._passe([{"email": "Partante@Example.TEST", "is_active": False}])
        self.assertEqual(bilan["archives"], 1)

    def test_archiver_coupe_bel_et_bien_les_surfaces_mobiles(self):
        """🔴 La raison d'être du pont, éprouvée de bout en bout.

        Archiver n'est pas le but : couper les téléphones l'est. Si un registre
        d'appareils est présent sur ce banc, son jeton doit cesser de résoudre
        au moment même où le pont archive.
        """
        if "sms.archive.mobile.device" not in self.env:
            self.skipTest("bf_sms_archive absent de ce banc")
        self.icp.set_param("bf_authentik.archive_enabled", "1")
        personne = self._usager("partante@example.test")
        Appareil = self.env["sms.archive.mobile.device"]
        appareil = Appareil._issue(personne.id)
        jeton = appareil.sudo().device_token
        self.assertTrue(Appareil._resolve(jeton))

        self._passe([{"email": "partante@example.test", "is_active": False}])

        self.assertFalse(Appareil._resolve(jeton),
                         "un départ noté chez Authentik doit couper le téléphone")
