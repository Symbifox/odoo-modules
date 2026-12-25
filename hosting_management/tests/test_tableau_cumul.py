# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Le tableau de bord d'hébergement s'ouvre sans relire trente jours de
relevés, et sans changer un seul chiffre.

L'oracle est la requête d'avant le cumul, recopiée telle quelle sauf la
portée, bornée aux services de l'essai : relancée sur la base entière, elle
coûterait dix secondes par comparaison. Chaque comparaison porte sur les
COMPTEURS bruts, pas sur des pourcentages arrondis qui cacheraient un relevé de
trop.
"""

import random
from datetime import timedelta

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.hosting_health_hourly import heure_de

ORACLE_SQL = """
    WITH service_ids AS (
        SELECT id FROM hosting_service
        WHERE state = 'active' AND active
          AND NOT COALESCE(health_exempt, false)
          AND id IN %(ids)s
    ),
    latest_check AS (
        SELECT DISTINCT ON (service_id)
            service_id, status, check_date
        FROM hosting_health_check
        WHERE service_id IN (SELECT id FROM service_ids)
          AND NOT excluded_from_stats
        ORDER BY service_id, check_date DESC
    ),
    agg AS (
        SELECT
            hc.service_id,
            COUNT(*) FILTER (
                WHERE hc.check_date >= NOW() - INTERVAL '24 hours'
            ) AS total_24h,
            COUNT(*) FILTER (
                WHERE hc.check_date >= NOW() - INTERVAL '24 hours'
                  AND hc.status = 'up'
            ) AS up_24h,
            COUNT(*) FILTER (
                WHERE hc.check_date >= NOW() - INTERVAL '7 days'
            ) AS total_7d,
            COUNT(*) FILTER (
                WHERE hc.check_date >= NOW() - INTERVAL '7 days'
                  AND hc.status = 'up'
            ) AS up_7d,
            COUNT(*) AS total_30d,
            COUNT(*) FILTER (WHERE hc.status = 'up') AS up_30d,
            ROUND(AVG(hc.response_time_ms) FILTER (
                WHERE hc.status = 'up' AND hc.response_time_ms > 0
            ))::int AS avg_ms
        FROM hosting_health_check hc
        WHERE hc.service_id IN (SELECT id FROM service_ids)
          AND hc.check_date >= NOW() - INTERVAL '30 days'
          AND NOT hc.excluded_from_stats
          AND hc.status != 'unknown'
        GROUP BY hc.service_id
    )
    SELECT
        hs.id AS service_id,
        COALESCE(lc.status, 'unknown') AS current_status,
        lc.check_date AS last_check,
        COALESCE(a.total_24h, 0) AS total_24h,
        COALESCE(a.up_24h, 0) AS up_24h,
        COALESCE(a.total_7d, 0) AS total_7d,
        COALESCE(a.up_7d, 0) AS up_7d,
        COALESCE(a.total_30d, 0) AS total_30d,
        COALESCE(a.up_30d, 0) AS up_30d,
        COALESCE(a.avg_ms, 0) AS avg_response_ms
    FROM hosting_service hs
    LEFT JOIN latest_check lc ON lc.service_id = hs.id
    LEFT JOIN agg a ON a.service_id = hs.id
    WHERE hs.state = 'active' AND hs.active
      AND NOT COALESCE(hs.health_exempt, false)
      AND hs.id IN %(ids)s
"""

CLES = ("current_status", "last_check", "total_24h", "up_24h", "total_7d",
        "up_7d", "total_30d", "up_30d", "avg_response_ms")


@tagged("post_install", "-at_install")
class TestTableauCumul(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.maintenant = cls.env.cr.now()
        cls.software = cls.env["hosting.software"].create({
            "name": "Logiciel de test cumul",
            "code": "ESSAI-CUMUL",
            "software_type": "self_hosted",
        })
        cls.partner = cls.env["res.partner"].create({"name": "Client de test cumul"})
        cls.services = cls.env["hosting.service"].create([{
            "name": "Service de test cumul %s" % i,
            "partner_id": cls.partner.id,
            "software_id": cls.software.id,
            "state": "active",
        } for i in range(3)])
        # Un service sans aucun relevé : il doit sortir à zéro partout, des
        # deux côtés.
        cls.muet = cls.services[2]
        cls.Check = cls.env["hosting.health.check"]
        cls.Hourly = cls.env["hosting.health.hourly"]
        cls.Dashboard = cls.env["hosting.dashboard"]

    def setUp(self):
        super().setUp()
        # Le cumul de la base (elle peut avoir le sien) ne doit rien prouver à notre
        # place : chaque essai part d'un cumul vide et le bâtit lui-même.
        self.env.cr.execute("DELETE FROM hosting_health_hourly")
        self.Hourly.invalidate_model()
        self._semer()

    # ------------------------------------------------------------------
    # Données
    # ------------------------------------------------------------------

    def _semer(self):
        """31 jours de relevés pseudo-aléatoires, plus les bords de chaque fenêtre."""
        alea = random.Random(20)
        m = self.maintenant
        bords = []
        for duree in (timedelta(hours=24), timedelta(days=7), timedelta(days=30)):
            debut = m - duree
            hd = heure_de(debut)
            bords += [debut - timedelta(seconds=1), debut + timedelta(seconds=1),
                      hd, hd + timedelta(hours=1), hd + timedelta(hours=1) - timedelta(seconds=1)]
        # Le début de l'heure en cours et un relevé daté dans le futur : l'un et
        # l'autre restent hors du cumul et doivent compter quand même.
        bords += [heure_de(m), m + timedelta(hours=2)]
        valeurs = []
        for service in self.services - self.muet:
            # Dédoublonnées à la seconde, comme Odoo les range : deux relevés
            # d'un service à la même seconde rendraient « le dernier » ambigu.
            dates = {b.replace(microsecond=0) for b in bords}
            moment = m - timedelta(days=31)
            while moment < m:
                moment += timedelta(minutes=alea.randint(20, 55), seconds=alea.randint(0, 59))
                dates.add(moment.replace(microsecond=0))
            for date in sorted(dates):
                tirage = alea.random()
                status = ("up" if tirage < 0.80 else "down" if tirage < 0.88
                          else "timeout" if tirage < 0.93 else "degraded" if tirage < 0.97
                          else "unknown")
                valeurs.append({
                    "service_id": service.id,
                    "check_date": date,
                    "status": status,
                    "response_time_ms": alea.choice([0, 0, alea.randint(5, 4000)]),
                    "excluded_from_stats": alea.random() < 0.05,
                })
        self.Check.create(valeurs)

    # ------------------------------------------------------------------
    # Comparaison
    # ------------------------------------------------------------------

    def _oracle(self):
        self.env.flush_all()
        self.env.cr.execute(ORACLE_SQL, {"ids": tuple(self.services.ids)})
        return {r["service_id"]: {k: r[k] for k in CLES} for r in self.env.cr.dictfetchall()}

    def _nouveau(self):
        return {r["service_id"]: {k: r[k] for k in CLES}
                for r in self.Dashboard._uptime_rows() if r["service_id"] in self.services.ids}

    def assertMemesChiffres(self, etape):
        attendu, obtenu = self._oracle(), self._nouveau()
        self.assertEqual(set(attendu), set(self.services.ids), etape)
        self.assertEqual(obtenu, attendu, "%s : le tableau ne rend plus les chiffres d'avant" % etape)
        # Les essais ne doivent pas passer sur des données qui ne prouvent rien.
        for sid in (self.services - self.muet).ids:
            self.assertGreater(attendu[sid]["total_30d"], 500, etape)
            self.assertGreater(attendu[sid]["total_24h"], 0, etape)
        self.assertEqual(attendu[self.muet.id]["total_30d"], 0, etape)

    def _lignes_du_cumul(self):
        self.env.cr.execute(
            "SELECT COUNT(*) FROM hosting_health_hourly WHERE service_id IN %s",
            (tuple(self.services.ids),))
        return self.env.cr.fetchone()[0]

    # ------------------------------------------------------------------
    # Essais : les chiffres
    # ------------------------------------------------------------------

    def test_sans_cumul_memes_chiffres(self):
        self.assertEqual(self._lignes_du_cumul(), 0)
        self.assertMemesChiffres("sans cumul")

    def test_avec_cumul_memes_chiffres(self):
        self.Hourly._cron_cumuler()
        self.assertGreater(self._lignes_du_cumul(), 1000,
                           "le cumul n'a rien cumulé : l'essai ne prouverait rien")
        self.assertMemesChiffres("avec cumul")
        # Un second passage ne change rien.
        self.Hourly._cron_cumuler()
        self.assertMemesChiffres("second passage")

    def test_le_cumul_s_arrete_a_l_heure_entamee(self):
        """La couverture ne dépasse jamais l'heure en cours : un relevé de l'heure
        entamée, ou du futur, se lit encore en brut."""
        self.Hourly._cron_cumuler()
        self.assertLessEqual(self.Hourly._couvert_jusqu_a(), heure_de(self.maintenant))
        self.env.cr.execute(
            "SELECT COUNT(*) FROM hosting_health_hourly WHERE hour >= %s",
            (heure_de(self.maintenant),))
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_releve_tardif_recalcule_son_heure(self):
        self.Hourly._cron_cumuler()
        service = self.services[0]
        vieux = (self.maintenant - timedelta(days=3, minutes=17)).replace(microsecond=0)
        self.Check.create([
            {"service_id": service.id, "check_date": vieux, "status": "down"},
            {"service_id": service.id, "check_date": vieux + timedelta(seconds=7),
             "status": "up", "response_time_ms": 1234},
        ])
        self.assertMemesChiffres("relevés tardifs")

    def test_releve_de_l_heure_en_cours_ne_touche_pas_le_cumul(self):
        self.Hourly._cron_cumuler()
        avant = self._lignes_du_cumul()
        couvert = self.Hourly._couvert_jusqu_a()
        self.Check.create({"service_id": self.services[0].id, "status": "up",
                           "check_date": self.maintenant.replace(microsecond=0)})
        self.assertEqual(self._lignes_du_cumul(), avant)
        self.assertEqual(self.Hourly._couvert_jusqu_a(), couvert)
        self.assertMemesChiffres("relevé de l'heure en cours")

    def test_exclusion_basculee_apres_coup(self):
        self.Hourly._cron_cumuler()
        cibles = self.Check.search([
            ("service_id", "=", self.services[0].id),
            ("check_date", "<", self.maintenant - timedelta(days=2)),
            ("check_date", ">", self.maintenant - timedelta(days=9)),
            ("status", "=", "down"),
        ], limit=5)
        self.assertTrue(cibles)
        cibles.action_toggle_exclusion()
        self.assertMemesChiffres("exclusion basculée")
        cibles.action_toggle_exclusion()
        self.assertMemesChiffres("exclusion rebasculée")

    def test_releve_deplace_change_de_service_et_d_etat(self):
        self.Hourly._cron_cumuler()
        releve = self.Check.search([
            ("service_id", "=", self.services[0].id),
            ("check_date", "<", self.maintenant - timedelta(days=12)),
            ("status", "=", "up"), ("excluded_from_stats", "=", False),
        ], limit=1)
        self.assertTrue(releve)
        releve.write({"check_date": releve.check_date + timedelta(days=5, minutes=31)})
        self.assertMemesChiffres("relevé déplacé")
        releve.write({"service_id": self.services[1].id})
        self.assertMemesChiffres("relevé changé de service")
        releve.write({"status": "unknown"})
        self.assertMemesChiffres("relevé passé à inconnu")
        releve.write({"status": "up", "response_time_ms": 999})
        self.assertMemesChiffres("temps de réponse changé")

    def test_releve_supprime(self):
        self.Hourly._cron_cumuler()
        cibles = self.Check.search([
            ("service_id", "=", self.services[1].id),
            ("check_date", "<", self.maintenant - timedelta(days=1)),
            ("check_date", ">", self.maintenant - timedelta(days=20)),
        ], limit=40)
        self.assertEqual(len(cibles), 40)
        cibles.unlink()
        self.assertMemesChiffres("relevés supprimés")

    def test_purge_le_cumul_suit_le_brut(self):
        """La purge efface en SQL, sans passer par `unlink` : le cumul doit suivre."""
        self.Hourly._cron_cumuler()
        self.env["ir.config_parameter"].sudo().set_param(
            "hosting.health_check_retention_days", "25")
        self.Check._cron_consolidate_and_purge()
        self.Check.invalidate_model()
        self.env.cr.execute(
            "SELECT COUNT(*) FROM hosting_health_check WHERE service_id IN %s AND check_date < %s",
            (tuple(self.services.ids), self.maintenant - timedelta(days=26)))
        self.assertEqual(self.env.cr.fetchone()[0], 0, "la purge n'a rien purgé")
        self.assertMemesChiffres("après purge")

    def test_cron_relit_les_dernieres_heures(self):
        """Une transaction longue (« Tout rafraîchir ») valide ses relevés APRÈS le
        passage du cron, sans que son crochet ait vu la couverture neuve : le
        passage suivant doit les ramasser. Le relevé est posé en SQL, comme s'il
        avait échappé au crochet."""
        self.Hourly._cron_cumuler()
        heure = heure_de(self.maintenant) - timedelta(hours=2)
        self.env.cr.execute("""
            INSERT INTO hosting_health_check
                (service_id, check_date, status, response_time_ms, excluded_from_stats)
            VALUES (%s, %s, 'down', 0, false), (%s, %s, 'up', 321, false)
        """, (self.services[0].id, heure + timedelta(minutes=13, seconds=3),
              self.services[0].id, heure + timedelta(minutes=14, seconds=5)))
        self.Check.invalidate_model()
        # Avant le passage suivant, le tableau relit ces heures en brut.
        self.assertMemesChiffres("relevés validés après le cron, avant le passage suivant")
        self.Hourly._cron_cumuler()
        # Et le cron a corrigé l'heure elle-même : c'est elle que le tableau lira
        # quand elle sortira des dernières heures.
        self.env.cr.execute("""
            SELECT COALESCE(SUM(check_count), 0) FROM hosting_health_hourly
            WHERE service_id = %s AND hour = %s
        """, (self.services[0].id, heure))
        cumule = self.env.cr.fetchone()[0]
        self.env.cr.execute("""
            SELECT COUNT(*) FROM hosting_health_check
            WHERE service_id = %s AND check_date >= %s AND check_date < %s
              AND NOT excluded_from_stats AND status != 'unknown'
        """, (self.services[0].id, heure, heure + timedelta(hours=1)))
        self.assertEqual(cumule, self.env.cr.fetchone()[0],
                         "le cron n'a pas relu une heure déjà cumulée")
        self.assertMemesChiffres("relevés validés après le cron")

    def test_heure_figee_sans_un_releve_tardif(self):
        """Le cron a figé une heure récente de travers (un relevé validé après lui,
        que le crochet n'aurait pas vu) : le tableau doit quand même compter juste.
        Ici le crochet VOIT le relevé et recalcule l'heure ;
        c'est le « +5 » posé à la main après lui qui la fausse, et que la relecture
        brute des dernières heures doit ignorer."""
        self.Hourly._cron_cumuler()
        heure = heure_de(self.maintenant) - timedelta(hours=1)
        self.Check.create({"service_id": self.services[0].id, "status": "down",
                           "check_date": heure + timedelta(minutes=59, seconds=58)})
        self.env.cr.execute(
            "UPDATE hosting_health_hourly SET check_count = check_count + 5 "
            "WHERE service_id = %s AND hour = %s", (self.services[0].id, heure))
        self.Hourly.invalidate_model()
        self.assertMemesChiffres("heure récente figée de travers")

    def test_dernier_releve_exclu(self):
        """Le dernier relevé exclu des statistiques ne dit pas l'état courant."""
        self.Hourly._cron_cumuler()
        service = self.services[0]
        futur = (self.maintenant + timedelta(hours=3)).replace(microsecond=0)
        self.Check.create({"service_id": service.id, "check_date": futur,
                           "status": "down", "excluded_from_stats": True})
        resultat = self._nouveau()[service.id]
        self.assertNotEqual(resultat["last_check"], futur)
        self.assertMemesChiffres("dernier relevé exclu")

    def test_cron_rattrape_un_retard(self):
        """Le cron arrêté deux jours : au passage suivant, les heures manquantes
        sont cumulées, et d'ici là, le brut les couvre."""
        self.Hourly._cron_cumuler()
        self.env.cr.execute("DELETE FROM hosting_health_hourly WHERE hour >= %s",
                            (heure_de(self.maintenant - timedelta(days=2)),))
        self.Hourly.invalidate_model()
        self.assertMemesChiffres("cron en retard")
        # Un relevé tardif tombé dans le trou : son crochet ne doit pas lui créer
        # une heure, qui ferait passer tout le trou pour cumulé (et vide).
        couvert = self.Hourly._couvert_jusqu_a()
        self.Check.create({
            "service_id": self.services[0].id, "status": "up", "response_time_ms": 77,
            "check_date": (self.maintenant - timedelta(days=1, minutes=3)).replace(microsecond=0),
        })
        self.assertEqual(self.Hourly._couvert_jusqu_a(), couvert)
        self.assertMemesChiffres("relevé tardif dans le trou")
        self.Hourly._cron_cumuler()
        self.assertMemesChiffres("cron rattrapé")
        self.assertEqual(self.Hourly._couvert_jusqu_a(), heure_de(self.maintenant))


@tagged("post_install", "-at_install")
class TestChiffresGardes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ICP = cls.env["ir.config_parameter"].sudo()
        cls.utilisateur = new_test_user(
            cls.env, login="hebergement_essai",
            groups="base.group_user,hosting_management.group_hosting_user")
        cls.autre = new_test_user(
            cls.env, login="hebergement_essai_b",
            groups="base.group_user,hosting_management.group_hosting_user")

    def setUp(self):
        super().setUp()
        # Sans une seconde langue active, l'essai de la clé par langue ne
        # prouverait rien.
        self.env["res.lang"]._activate_lang("fr_CA")

    def _tableau(self, user=None, lang="en_US"):
        return self.env["hosting.dashboard"].with_user(user or self.utilisateur).with_context(lang=lang)

    def test_ouverture_sert_le_calcul_garde(self):
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        premier = self._tableau().get_dashboard_data(use_kept=True)
        self.assertFalse(premier["kept"])
        self.assertTrue(premier["computed_at"])
        second = self._tableau().get_dashboard_data(use_kept=True)
        self.assertTrue(second["kept"], "l'ouverture devait servir le calcul gardé")
        self.assertEqual(second["computed_at"], premier["computed_at"])
        sans_marques = {k: v for k, v in second.items() if k not in ("kept", "computed_at")}
        self.assertEqual(sans_marques, {k: v for k, v in premier.items()
                                        if k not in ("kept", "computed_at")},
                         "le calcul gardé ne rend pas ce qui a été calculé")

    def test_actualiser_recalcule_toujours(self):
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        self._tableau().get_dashboard_data(use_kept=True)
        frais = self._tableau().get_dashboard_data()
        self.assertFalse(frais["kept"], "sans use_kept, le tableau doit recalculer")

    def test_zero_minute_ne_garde_rien(self):
        self.ICP.set_param("hosting.dashboard_keep_minutes", "0")
        self._tableau().get_dashboard_data(use_kept=True)
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"])
        self.assertFalse(self.env["hosting.dashboard.snapshot"].sudo().search_count(
            [("user_id", "=", self.utilisateur.id)]))

    def test_reglage_illisible_ne_garde_rien(self):
        self.ICP.set_param("hosting.dashboard_keep_minutes", "quinze")
        self._tableau().get_dashboard_data(use_kept=True)
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"])

    def test_calcul_trop_vieux_est_recalcule(self):
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        self._tableau().get_dashboard_data(use_kept=True)
        garde = self.env["hosting.dashboard.snapshot"].sudo().search(
            [("user_id", "=", self.utilisateur.id)])
        self.assertEqual(len(garde), 1)
        garde.computed_at = self.env.cr.now() - timedelta(minutes=16)
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"])

    def test_calcul_garde_par_personne_et_par_langue(self):
        """Les chiffres suivent les droits et les libellés la langue : le calcul
        d'une personne ne se sert ni à une autre, ni dans une autre langue."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        self._tableau().get_dashboard_data(use_kept=True)
        self.assertFalse(self._tableau(self.autre).get_dashboard_data(use_kept=True)["kept"])
        self.assertFalse(self._tableau(lang="fr_CA").get_dashboard_data(use_kept=True)["kept"])

    def test_simple_usager_peut_ouvrir(self):
        """Un usager de l'hébergement sans droit d'écriture range quand même son
        calcul : le rangement passe en sudo, jamais par ses droits."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        self.assertFalse(self.utilisateur.has_group("base.group_system"))
        self._tableau().get_dashboard_data(use_kept=True)
        self.assertTrue(self._tableau().get_dashboard_data(use_kept=True)["kept"])

    def _service_sonde(self):
        software = self.env["hosting.software"].create({
            "name": "Logiciel gardé cumul", "code": "ESSAI-GARDE", "software_type": "self_hosted"})
        partner = self.env["res.partner"].create({"name": "Client gardé cumul"})
        return self.env["hosting.service"].create({
            "name": "Service gardé cumul", "partner_id": partner.id,
            "software_id": software.id, "state": "active"})

    def test_panne_survenue_depuis_le_calcul(self):
        """On rouvre le tableau après une alerte : le calcul gardé, d'avant la
        panne, ne doit pas être servi."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        service = self._service_sonde()
        Check = self.env["hosting.health.check"]
        Check.create({"service_id": service.id, "status": "up",
                      "check_date": (self.env.cr.now() - timedelta(minutes=8)).replace(microsecond=0)})
        self._tableau().get_dashboard_data(use_kept=True)
        # Un relevé de plus, dans le même état : le calcul gardé reste bon.
        Check.create({"service_id": service.id, "status": "up",
                      "check_date": (self.env.cr.now() - timedelta(minutes=2)).replace(microsecond=0)})
        self.assertTrue(self._tableau().get_dashboard_data(use_kept=True)["kept"])
        Check.create({"service_id": service.id, "status": "down",
                      "check_date": (self.env.cr.now() - timedelta(minutes=1)).replace(microsecond=0)})
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"],
                         "un calcul gardé d'avant la panne a été servi")

    def test_panne_finie_depuis_le_calcul(self):
        """La panne a fini depuis : un calcul qui la montrait se refait."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        service = self._service_sonde()
        Check = self.env["hosting.health.check"]
        Check.create({"service_id": service.id, "status": "down",
                      "check_date": (self.env.cr.now() - timedelta(minutes=8)).replace(microsecond=0)})
        self._tableau().get_dashboard_data(use_kept=True)
        # Une panne qui dure n'empêche pas le gardé : un relevé « down » de plus.
        Check.create({"service_id": service.id, "status": "down",
                      "check_date": (self.env.cr.now() - timedelta(minutes=3)).replace(microsecond=0)})
        self.assertTrue(self._tableau().get_dashboard_data(use_kept=True)["kept"],
                        "une panne chronique ne doit pas rendre le gardé inutilisable")
        Check.create({"service_id": service.id, "status": "up",
                      "check_date": (self.env.cr.now() - timedelta(minutes=1)).replace(microsecond=0)})
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"])

    def test_releve_exclu_ne_dit_pas_l_etat(self):
        """L'état courant se lit au dernier relevé NON exclu, comme le tableau le
        calcule. Un relevé exclu ne rouvre pas le calcul, et surtout il ne masque
        pas une vraie panne : un « up » exclu après un vrai « down » ne doit pas
        faire servir le calcul tout vert."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        service = self._service_sonde()
        Check = self.env["hosting.health.check"]

        def releve(status, minutes, exclu=False):
            Check.create({"service_id": service.id, "status": status,
                          "excluded_from_stats": exclu,
                          "check_date": (self.env.cr.now() - timedelta(minutes=minutes)).replace(microsecond=0)})

        releve("up", 8)
        self._tableau().get_dashboard_data(use_kept=True)
        releve("down", 3, exclu=True)
        self.assertTrue(self._tableau().get_dashboard_data(use_kept=True)["kept"],
                        "un relevé exclu a changé l'état courant")
        releve("down", 2)
        releve("up", 1, exclu=True)
        self.assertFalse(self._tableau().get_dashboard_data(use_kept=True)["kept"],
                         "un « up » exclu a masqué une vraie panne : calcul gardé servi")

    def test_societe_retiree_plus_de_calcul_garde(self):
        """Une société retirée à la personne, un onglet resté ouvert qui la porte
        encore dans son contexte : pas de calcul gardé fait avec elle, l'erreur
        d'accès d'avant."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        autre = self.env["res.company"].create({"name": "Société B cumul"})
        self.utilisateur.company_ids = [(4, autre.id)]
        societes = [self.utilisateur.company_id.id, autre.id]

        def tableau():
            return self._tableau().with_context(allowed_company_ids=societes)

        tableau().get_dashboard_data(use_kept=True)
        self.assertTrue(tableau().get_dashboard_data(use_kept=True)["kept"])
        self.utilisateur.company_ids = [(3, autre.id)]
        with self.assertRaises(AccessError):
            tableau().get_dashboard_data(use_kept=True)

    def test_reglage_demesure_garde_un_an(self):
        """Un réglage démesuré ne fait pas tomber l'ouverture."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "2000000000")
        self._tableau().get_dashboard_data(use_kept=True)
        self.assertTrue(self._tableau().get_dashboard_data(use_kept=True)["kept"])

    def test_droit_perdu_plus_de_calcul_garde(self):
        """Quelqu'un retiré de l'hébergement ne relit pas son dernier calcul : il
        reçoit l'erreur d'accès d'avant."""
        self.ICP.set_param("hosting.dashboard_keep_minutes", "15")
        self._tableau().get_dashboard_data(use_kept=True)
        self.utilisateur.groups_id = [(3, self.env.ref("hosting_management.group_hosting_user").id)]
        self.assertFalse(self.utilisateur.has_group("hosting_management.group_hosting_user"))
        with self.assertRaises(AccessError):
            self._tableau().get_dashboard_data(use_kept=True)
