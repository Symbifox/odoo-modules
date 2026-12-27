# -*- coding: utf-8 -*-
"""La collecte d'alertes, éprouvée sur des enregistrements réels.

Ce qui est en jeu n'est pas le JSON, c'est le tri : ce qui mérite du rouge, ce
qui n'en mérite pas, et surtout ce qui doit apparaître alors qu'aucun champ n'a
bougé — une sauvegarde devient en retard parce que le temps passe, pas parce
qu'on l'a écrite.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestMobileAlerts(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Service = cls.env["hosting.service"]
        cls.partner = cls.env["res.partner"].create({"name": "Client Épreuve"})
        cls.software = cls.env["hosting.software"].create(
            {"name": "Logiciel Épreuve", "code": "epreuve"})
        # ⚠️ La fenêtre de maintenance (1 h à 3 h 30 à Toronto sur BF) tait les
        # pannes depuis 18.0.1.3.0 : lancés la nuit, les essais de panne
        # échouaient pour cette seule raison (vécu le 2026-10-12, 3 h 05). Éteinte
        # ici ; l'essai de la fenêtre la rallume par `patch`.
        cls.env["ir.config_parameter"].sudo().set_param(
            "hosting.maintenance_window_enabled", "False")

    def _service(self, name, **vals):
        return self.Service.create(dict(
            {
                "name": name,
                "partner_id": self.partner.id,
                "software_id": self.software.id,
                "state": "active",
            },
            **vals,
        ))

    def test_parc_en_sante_ne_leve_rien(self):
        alerts = self.Service.mobile_alerts()

        self.assertTrue(alerts["ok"])
        self.assertEqual("none", alerts["severity"])
        self.assertEqual("", alerts["summary"])

    def test_un_service_a_terre_passe_au_rouge(self):
        service = self._service("nextcloud-epreuve")
        # ⚠️ `is_service_up` se DÉDUIT du dernier relevé de santé : le poser
        # directement ne tient pas, le calcul le réécrit. Désormais, un
        # service jamais sondé le rend FAUX (il ne se lit plus « en ligne »
        # sans mesure) et c'est l'état `no_data` qui le garde hors des
        # alertes — voir le test suivant.
        # Deux relevés : la règle de ntfy et du courriel (18.0.1.3.0).
        now = fields.Datetime.now()
        for minutes in (1, 0):
            self.env["hosting.health.check"].create({
                "service_id": service.id,
                "check_date": now - timedelta(minutes=minutes),
                "status": "down",
            })

        alerts = self.Service.mobile_alerts()
        mine = [a for a in alerts["alerts"] if a["id"] == service.id
                and a["kind"] == "down"]

        self.assertEqual("down", alerts["severity"])
        self.assertEqual(1, len(mine))
        self.assertIn("Client Épreuve", mine[0]["service"])

    def test_un_service_jamais_sonde_n_est_pas_une_panne(self):
        """Sans relevé, on ne sait pas — et on ne crie pas au feu pour autant.

        Un parc où l'on vient d'ajouter dix services ne doit pas s'allumer en
        rouge le temps de les brancher.

        ⚠️ La raison a changé : `is_service_up` rend maintenant FAUX
        sans relevé (dire « en ligne » sans mesure était le mensonge qui a coûté
        la panne du 2026-11-06). Ce qui tient cet essai, c'est que la bannière
        juge sur l'ÉTAT mesuré — `last_health_status in (down, timeout,
        degraded)` — et qu'un service sans relevé porte `no_data`.
        """
        service = self._service("jamais-sonde")

        alerts = self.Service.mobile_alerts()

        self.assertFalse([a for a in alerts["alerts"] if a["id"] == service.id])

    def test_un_disque_plein_reste_un_avertissement(self):
        # `storage_alert` et `storage_used_percent` sont calculés : on remplit
        # ce dont ils dépendent, sinon le calcul écrase la valeur posée.
        service = self._service("disque-epreuve", storage_quota_gb=100.0,
                                storage_used_gb=93.0)

        alerts = self.Service.mobile_alerts()
        mine = [a for a in alerts["alerts"] if a["id"] == service.id
                and a["kind"] == "storage"]

        self.assertEqual("warning", alerts["severity"],
                         "un disque plein n'est pas une panne")
        self.assertEqual(1, len(mine))
        self.assertIn("93", mine[0]["detail"])

    def test_une_sauvegarde_en_retard_se_voit_sans_qu_aucun_champ_ne_bouge(self):
        """Le cœur du sujet : la péremption vient du TEMPS.

        `hosting.backup.repository.is_stale` est un calcul stocké qui ne dépend
        que de `latest_snapshot_date`. Un dépôt dont la date ne change plus ne
        le verra jamais basculer — d'où le recalcul dans la collecte, et d'où
        ce test, qui vérifie que le dépôt ressort MÊME SI `is_stale` ment.
        """
        vieux = fields.Datetime.now() - timedelta(hours=40)
        repo = self.env["hosting.backup.repository"].create({
            "name": "restic-epreuve",
            "latest_snapshot_date": vieux,
        })
        # ⚠️ Vider d'abord : le calcul de `is_stale` est encore EN ATTENTE
        # après le create, et il repasserait après notre UPDATE — le test
        # passerait alors pour la mauvaise raison, sans que rien ne le dise.
        repo.flush_recordset()
        self.env.cr.execute(
            "UPDATE hosting_backup_repository SET is_stale = false WHERE id = %s",
            (repo.id,),
        )
        repo.invalidate_recordset(["is_stale"])
        # La prémisse, affirmée : sans elle le test passerait pour la mauvaise
        # raison le jour où `is_stale` deviendrait fiable.
        self.assertFalse(repo.is_stale, "le champ doit bien mentir ici")

        alerts = self.Service.mobile_alerts()
        mine = [a for a in alerts["alerts"] if a["kind"] == "backup"
                and a["id"] == repo.id]

        self.assertEqual(1, len(mine), "le dépôt périmé doit ressortir")
        self.assertEqual("warning", alerts["severity"])

    def test_le_seuil_des_sauvegardes_suit_le_parametre_commun(self):
        """Le mobile lit `hosting.backup_stale_hours`, comme le reste
        du module. Un dépôt vieux de 30 h n'est pas en retard à 36 h, et l'est
        à 27 h ; le libellé nomme le seuil en vigueur."""
        # Les dépôts réels de la base copiée seraient en retard eux aussi, et
        # la liste est coupée à MAX_ALERTS : remis à l'heure dans la
        # transaction, ils ne masquent plus celui de l'épreuve.
        self.env["hosting.backup.repository"].search(
            [("latest_snapshot_date", "!=", False)],
        ).write({"latest_snapshot_date": fields.Datetime.now()})
        repo = self.env["hosting.backup.repository"].create({
            "name": "restic-30h",
            "latest_snapshot_date": fields.Datetime.now() - timedelta(hours=30),
        })
        Param = self.env["ir.config_parameter"].sudo()

        def mine():
            return [a for a in self.Service.mobile_alerts()["alerts"]
                    if a["kind"] == "backup" and a["id"] == repo.id]

        Param.set_param("hosting.backup_stale_hours", "36")
        self.assertEqual([], mine(), "30 h n'est pas un retard à 36 h")

        Param.set_param("hosting.backup_stale_hours", "27")
        alertes = mine()
        self.assertEqual(1, len(alertes), "30 h est un retard à 27 h")
        self.assertIn("27", alertes[0]["detail"])

    def test_un_depot_jamais_sauvegarde_n_est_pas_en_retard(self):
        """Sans date, il n'y a rien à comparer — et un dépôt neuf n'est pas
        une alerte, sinon toute création en produirait une."""
        repo = self.env["hosting.backup.repository"].create({
            "name": "restic-neuf",
        })

        alerts = self.Service.mobile_alerts()

        self.assertFalse([a for a in alerts["alerts"] if a["kind"] == "backup"
                          and a["id"] == repo.id])

    def test_le_compte_reste_juste_meme_tronque(self):
        for i in range(30):
            self._service("plein-%02d" % i, storage_quota_gb=100.0,
                          storage_used_gb=95.0)

        alerts = self.Service.mobile_alerts()

        self.assertGreaterEqual(alerts["count"], 30)
        self.assertLessEqual(len(alerts["alerts"]), 25,
                             "la liste est bornée, pas le compte")

    def test_un_service_suspendu_ne_compte_plus(self):
        service = self._service("suspendu-epreuve", storage_quota_gb=100.0,
                                storage_used_gb=99.0)
        service.state = "suspended"

        alerts = self.Service.mobile_alerts()

        self.assertFalse([a for a in alerts["alerts"] if a["id"] == service.id])

    def test_on_peut_ecarter_les_entretiens_sans_perdre_les_pannes(self):
        """Le réglage de l'app : « hébergement seulement », sans les entretiens.

        Le tri se fait ici et pas dans l'app parce que le résumé est une phrase
        accordée : la filtrer côté client obligerait à réécrire cet accord
        ailleurs, donc à le corriger à deux endroits.
        """
        service = self._service("plein-filtre", storage_quota_gb=100.0,
                                storage_used_gb=97.0)
        due = self.env["hosting.maintenance.schedule"].search(
            [("next_due", "<", fields.Date.today())], limit=1)

        sans = self.Service.mobile_alerts(kinds=["down", "storage", "backup"])

        self.assertFalse([a for a in sans["alerts"] if a["kind"] == "maintenance"])
        self.assertTrue([a for a in sans["alerts"] if a["id"] == service.id],
                        "écarter les entretiens ne doit pas emporter le reste")
        self.assertNotIn("entretien", sans["summary"])
        if due:
            avec = self.Service.mobile_alerts()
            self.assertGreater(avec["count"], sans["count"])

    def test_aucun_genre_demande_veut_dire_tous(self):
        """`None` = tout : une app antérieure au réglage ne doit rien perdre."""
        self.assertEqual(
            self.Service.mobile_alerts()["count"],
            self.Service.mobile_alerts(kinds=None)["count"],
        )

    def test_le_resume_tient_en_une_ligne_et_s_accorde(self):
        summary = self.Service._mobile_alerts_summary([
            {"kind": "down"}, {"kind": "down"}, {"kind": "storage"},
        ])

        self.assertEqual("2 services hors ligne, 1 disque plein", summary)

    # ------------------------------------------------------------------
    # Pannes amorties et vraies lenteurs (18.0.1.3.0). ``degraded``
    # est une ERREUR HTTP (≥ 400), pas une lenteur : elle reste une panne.

    def _releves(self, service, releves):
        """Relevés du plus ANCIEN au plus récent, une minute d'écart.

        Chaque relevé : un statut, ou ``(statut, temps_ms)``.
        """
        now = fields.Datetime.now()
        n = len(releves)
        for i, releve in enumerate(releves):
            status, ms = releve if isinstance(releve, tuple) else (releve, 100)
            self.env["hosting.health.check"].create({
                "service_id": service.id,
                "check_date": now - timedelta(minutes=n - 1 - i),
                "status": status,
                "response_time_ms": ms,
            })

    def _genres(self, alerts, service):
        return [a["kind"] for a in alerts["alerts"] if a["id"] == service.id
                and a["kind"] in ("down", "slow")]

    def test_un_502_isole_ne_monte_pas(self):
        """95 des 131 épisodes mesurés tenaient en un seul relevé."""
        service = self._service("erreur-isolee")
        self._releves(service, ["up", "up", "degraded"])

        alerts = self.Service.mobile_alerts()

        self.assertEqual([], self._genres(alerts, service))

    def test_une_erreur_http_qui_dure_est_une_panne_rouge(self):
        service = self._service("erreur-502")
        self._releves(service, ["up", "degraded", "degraded"])
        self.env["hosting.health.check"].search(
            [("service_id", "=", service.id), ("status", "=", "degraded")]).write(
            {"http_status_code": 502})

        alerts = self.Service.mobile_alerts()

        self.assertEqual(["down"], self._genres(alerts, service))
        self.assertEqual("down", alerts["severity"])
        detail = [a["detail"] for a in alerts["alerts"] if a["id"] == service.id][0]
        self.assertEqual("Erreur HTTP 502", detail, "pas « Dégradé » : ce mot se lit « lent »")

    def test_une_coupure_isolee_attend_aussi_un_second_releve(self):
        service = self._service("coupure-isolee")
        self._releves(service, ["up", "up", "down"])

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_le_seuil_suit_le_reglage_de_ntfy(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "hosting.health_alert_min_consecutive", "3")
        service = self._service("seuil-trois")
        self._releves(service, ["up", "timeout", "down"])

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))
        self._releves(service, ["down"])
        self.assertEqual(["down"], self._genres(self.Service.mobile_alerts(), service))

    def test_une_app_3_22_recoit_toujours_les_erreurs(self):
        """L'app 3.22.0 nomme ``down,storage,backup`` : une erreur 502 qui dure
        doit lui arriver dans ``down``, comme avant (relecture adverse, tour 1)."""
        service = self._service("erreur-ancienne-app")
        self._releves(service, ["degraded", "degraded"])

        alerts = self.Service.mobile_alerts(kinds=["down", "storage", "backup"])

        self.assertEqual(["down"], self._genres(alerts, service))

    def test_une_vraie_lenteur_qui_dure_est_un_avertissement(self):
        service = self._service("lent-long")
        self._releves(service, [("up", 200)] + [("up", 7000)] * 5)

        alerts = self.Service.mobile_alerts()

        self.assertEqual(["slow"], self._genres(alerts, service))
        self.assertNotEqual("down", alerts["severity"], "une lenteur n'est jamais rouge")
        self.assertIn("1 service lent", alerts["summary"])

    def test_quatre_lents_ne_suffisent_pas(self):
        service = self._service("lent-quatre")
        self._releves(service, [("up", 200)] + [("up", 7000)] * 4)

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_une_reponse_rapide_casse_la_serie(self):
        service = self._service("lent-casse")
        self._releves(service, [("up", 7000)] * 2 + [("up", 300)] + [("up", 7000)] * 2)

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_un_premier_releve_en_panne_attend_le_second(self):
        """Un service sondé UNE seule fois, en panne : pas assez de relevés pour
        parler de panne (mutant « pas de minimum de relevés »)."""
        service = self._service("premier-releve")
        self._releves(service, ["down"])

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_une_lenteur_ne_compte_que_sur_assez_de_releves(self):
        """Trois relevés lents en tout, sans rien avant : la série n'existe pas."""
        service = self._service("lent-neuf")
        self._releves(service, [("up", 9000)] * 3)

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_un_releve_en_panne_casse_la_serie_lente(self):
        """Un délai dépassé porte un temps de réponse long, mais ce n'est pas une
        lenteur « up » : il casse la série."""
        service = self._service("lent-et-panne")
        self._releves(service, [("up", 9000)] * 2 + [("timeout", 9000)] + [("up", 9000)] * 2)

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))

    def test_le_seuil_de_lenteur_suit_le_reglage(self):
        """``hosting.response_time_threshold_ms`` fait foi, pas 5 s en dur."""
        service = self._service("lent-seuil")
        self._releves(service, [("up", 7000)] * 5)
        Param = self.env["ir.config_parameter"].sudo()

        Param.set_param("hosting.response_time_threshold_ms", "8000")
        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))
        Param.set_param("hosting.response_time_threshold_ms", "3000")
        alerts = self.Service.mobile_alerts()
        self.assertEqual(["slow"], self._genres(alerts, service))
        detail = [a["detail"] for a in alerts["alerts"] if a["id"] == service.id][0]
        self.assertIn("3 s", detail)

    def test_une_app_3_22_ne_recoit_pas_les_lenteurs(self):
        service = self._service("lent-ancienne-app")
        self._releves(service, [("up", 8000)] * 6)

        alerts = self.Service.mobile_alerts(kinds=["down", "storage", "backup"])

        self.assertEqual([], self._genres(alerts, service))

    def test_un_service_sous_silence_de_pose_ne_monte_pas(self):
        """Comme ntfy : les 502 attendus d'un déploiement se taisent."""
        service = self._service("pose-en-cours")
        self._releves(service, ["degraded", "degraded", "degraded"])
        service.health_silence_until = fields.Datetime.now() + timedelta(minutes=30)

        self.assertEqual([], self._genres(self.Service.mobile_alerts(), service))
        service.health_silence_until = fields.Datetime.now() - timedelta(minutes=1)
        self.assertEqual(["down"], self._genres(self.Service.mobile_alerts(), service),
                         "un silence échu ne cache plus rien")

    def test_la_fenetre_de_maintenance_tait_pannes_et_lenteurs_pas_les_disques(self):
        panne = self._service("panne-nuit")
        self._releves(panne, ["down", "down"])
        lent = self._service("lent-nuit")
        self._releves(lent, [("up", 9000)] * 5)
        disque = self._service("disque-nuit", storage_quota_gb=100.0, storage_used_gb=96.0)
        Service = type(self.Service)
        with patch.object(Service, "_is_in_maintenance_window", return_value=True):
            alerts = self.Service.mobile_alerts()
        self.assertEqual([], self._genres(alerts, panne))
        self.assertEqual([], self._genres(alerts, lent))
        self.assertTrue([a for a in alerts["alerts"] if a["id"] == disque.id and a["kind"] == "storage"])

    def test_la_fenetre_se_lit_une_fois_par_requete(self):
        """``_is_in_maintenance_window`` journalise à chaque appel : une requête
        ``/alerts`` la lit une fois, pas une par genre (relecture adverse, tour 3).
        Et pas du tout quand aucun genre de santé n'est demandé."""
        panne = self._service("panne-fenetre")
        self._releves(panne, ["down", "down"])
        lent = self._service("lent-fenetre")
        self._releves(lent, [("up", 9000)] * 5)
        Service = type(self.Service)
        with patch.object(Service, "_is_in_maintenance_window", return_value=True) as fenetre:
            alerts = self.Service.mobile_alerts()
        self.assertEqual(1, fenetre.call_count)
        self.assertEqual([], self._genres(alerts, panne))
        self.assertEqual([], self._genres(alerts, lent))

        with patch.object(Service, "_is_in_maintenance_window", return_value=False) as fenetre:
            alerts = self.Service.mobile_alerts()
        self.assertEqual(1, fenetre.call_count)
        self.assertEqual(["down"], self._genres(alerts, panne))
        self.assertEqual(["slow"], self._genres(alerts, lent))

        with patch.object(Service, "_is_in_maintenance_window", return_value=True) as fenetre:
            self.Service.mobile_alerts(kinds=["storage", "backup", "maintenance"])
        self.assertEqual(0, fenetre.call_count)

    def test_un_appel_isole_relit_la_fenetre(self):
        """Sans fenêtre passée par ``mobile_alerts``, la collecte d'un genre la lit
        elle-même : un appel direct ne doit pas ignorer la maintenance."""
        panne = self._service("panne-isolee")
        self._releves(panne, ["down", "down"])
        Service = type(self.Service)
        with patch.object(Service, "_is_in_maintenance_window", return_value=True):
            self.assertEqual([], [a for a in self.Service._mobile_alerts_down() if a["id"] == panne.id])
        with patch.object(Service, "_is_in_maintenance_window", return_value=False):
            self.assertTrue([a for a in self.Service._mobile_alerts_down() if a["id"] == panne.id])

    def test_le_resume_accorde_les_lenteurs(self):
        summary = self.Service._mobile_alerts_summary([
            {"kind": "down"}, {"kind": "slow"}, {"kind": "slow"},
        ])

        self.assertEqual("1 service hors ligne, 2 services lents", summary)
